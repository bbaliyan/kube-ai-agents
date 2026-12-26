#!/usr/bin/env bash
# Smoke test of the image of one stack of the task agents ($IMAGE): dotnet, node or java. Needs docker.
# First it makes the archive of a sample project of tests/task-stacks from the public registry, as the pipeline does.
# Then the entrypoint gets that archive from the servers of tests/task-agent. At last user 64000, the user of the build
# sandbox, builds the project without a network. Its tests use PostgreSQL and, for Node, Chromium.
#
# Not covered here: the sessions and the bundle, which are the same in each stack (tests/images/task-agent.sh), the
# sandbox itself, chromium-driver and SQL Server.
# Run: IMAGE=task-agent-node:local tests/images/task-agent-stack.sh node
#
# The scripts in single quotes expand in the container.
# shellcheck disable=SC2016
set -euo pipefail

: "${IMAGE:?set IMAGE}"
stack="${1:?name the stack}"
tests="$(cd "$(dirname "$0")/.." && pwd)"
run="task-agent-$stack-$$"
work=$(mktemp -d)
fail() { echo "FAIL: $*" >&2; exit 1; }
cleanup() {
  local status=$?
  [ "$status" = 0 ] || docker logs "$run" 2>&1 | tail -20 >&2 || true
  docker rm -f "$run" "$run-fill" "$run-servers" "$run-build" >/dev/null 2>&1 || true
  docker volume rm "$run-store" "$run-deps" >/dev/null 2>&1 || true
  docker network rm "$run" >/dev/null 2>&1 || true
  docker rmi "$run-servers" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

# changed: a file of the archive that gets another content, and what the build then says.
case "$stack" in
  dotnet)
    folder=nuget locks='packages.lock.json' manifests='*.csproj Directory.Build.props'
    tools='dotnet --version'
    fill='dotnet restore --locked-mode --packages /tmp/packages; cp /tmp/packages/*/*/*.nupkg "$archive"'
    # MSBuild gives its second process a socket in /tmp.
    build='dotnet test -m:1'
    changed='newtonsoft.json.*.nupkg' says='NU[0-9]+.*Newtonsoft.Json' ;;
  node)
    folder=npm locks='package-lock.json' manifests='package.json'
    tools='node --version; npm --version; test -s /usr/local/share/doc/node/LICENSE'
    fill='npm ci --ignore-scripts --cache /tmp/cache; mkdir "$archive/_cacache"; mv /tmp/cache/_cacache/content-v2 "$archive/_cacache/"'
    build='npm ci; npm run build; npm test'
    changed='' says='cached data for .* seems to be corrupted' ;;
  java)
    folder=m2 locks='.mvn/checksums/checksums.sha256' manifests='pom.xml'
    tools='java -version; mvn --version; test -x "$JAVA_HOME/bin/javac"'
    fill='export JAVA_HOME=/usr/lib/jvm/temurin; mvn -B -ntp -q -Dmaven.repo.local=/tmp/m2 -DskipTests verify
      mvn -B -ntp -q -Dmaven.repo.local=/tmp/m2 surefire:test -Dtest=CartTest
      cut -c67- .mvn/checksums/checksums.sha256 | tar -cf - -C /tmp/m2 -T - | tar -xf - -C "$archive"'
    build='mvn -B -ntp verify'
    changed='postgresql-*.jar' says='Checksum validation failed' ;;
  *) echo "unknown stack $stack" >&2; exit 2 ;;
esac

echo "== $stack: the archive of the sample project"
docker create --name "$run-fill" --user root -v "$run-store:/store" -e "folder=$folder" -e "locks=$locks" -e "manifests=$manifests" \
  --entrypoint bash "$IMAGE" -euo pipefail -c '
    git init --quiet --initial-branch main /tmp/repo
    cp -r /project/. /tmp/repo; cd /tmp/repo
    git add -A
    git -c user.name=test -c user.email=test@example.test commit --quiet -m base
    git clone --quiet --bare . /store/git
    git rev-parse HEAD >/store/base
    cp -r /project /store/project
    archive=/tmp/archive/$folder; mkdir -p "$archive" /store/deps/requests
    set -f; name() { git ls-files "$@" | LC_ALL=C sort | xargs sha256sum | sha256sum | cut -c1-64; }
    # In Git, "*/x" is an x in any directory below, and "*.csproj" is one in every directory.
    every() { for pattern; do printf "%s\n" ":(glob)**/$pattern"; done; }
    lock=$(name $(every $locks)); request=$(name $(every $manifests))
    tar -cf "/store/deps/requests/$request.tar" $(git ls-files $(every $locks)); set +f
    '"$fill"'
    tar -cf "/store/deps/$lock.tar" -C /tmp/archive .' >/dev/null
# A copy, because the Docker host can be another machine than this one.
docker cp -q "$tests/task-stacks/$stack" "$run-fill:/project"
docker start -a "$run-fill" >"$work/fill" 2>&1 || { tail -20 "$work/fill" >&2; fail "there is no archive"; }
docker cp -q "$run-fill:/store/base" "$work/base"

echo "== $stack: the entrypoint gets the archive"
docker build --quiet --tag "$run-servers" "$tests/task-agent" >/dev/null
docker network create --internal "$run" >/dev/null
docker run -d --name "$run-servers" --network "$run" --network-alias access-proxy.test -v "$run-store:/srv/stack:ro" "$run-servers" >/dev/null
printf 't0123456789ab-%s' "$(cat "$work/base")" >"$work/name"
docker create --name "$run" --network "$run" -v "$run-deps:/opt/deps" \
  -e TASK_REPOSITORY_URL=http://access-proxy.test/group/stack.git -e TASK_PACKAGE_URLS=http://access-proxy.test/repository/shop-deps/ \
  -e TASK_NAME_FILE=/tmp/name -e OPENCODE_GATEWAY_URL=http://access-proxy.test/v1 -e OPENCODE_MODEL=mock \
  -e OPENCODE_CONTEXT_LENGTH=32000 -e OPENCODE_OUTPUT_LENGTH=4000 -e OPENCODE_SERVER_PASSWORD=smoke-test-password "$IMAGE" >/dev/null
docker cp -q "$work/name" "$run:/tmp/name"
docker start "$run" >/dev/null
for _ in $(seq 120); do
  docker exec "$run" grep -qw serve /proc/1/cmdline 2>/dev/null && break
  sleep 0.5
done
# Runs a script in the workspace with the variables that the shell of the agent has.
in_repo() {
  docker exec -w /workspace/repo "$run" bash -euo pipefail -c '
    while IFS= read -r -d "" variable; do export "$variable"; done </proc/1/environ
    test "$(id -u)" = 10001
    '"$1"
}
in_repo "test -d /opt/deps/$folder" || fail "the entrypoint did not get the packages"

# refused <what> <message> <script>: the script must fail with the message.
refused() {
  local output
  output=$(in_repo "$3" 2>&1) && fail "$1: it did not fail"
  grep -qE "$2" <<<"$output" || fail "$1: another message: $output"
}
echo "== $stack: task-deps names what is wrong"
lock=$(in_repo "git ls-files | grep -F '${locks##*/}' | tail -1")
manifest=$(in_repo "git ls-files | grep -E '(package.json|csproj|pom.xml)$' | tail -1")
refused "a changed lock file" "git add.*$lock" "echo >>$lock; task-deps use"
refused "lock files that nobody approved" "there is no archive [0-9a-f]{64}.tar" "git add $lock; task-deps use"
in_repo "git reset --quiet --hard; test -d /opt/deps/$folder" || fail "a refused archive removed the packages"
refused "a manifest without a commit" "commit these files first: $manifest" "echo >>$manifest; task-deps pull"
refused "a manifest that nobody approved" "there are no lock files for these manifests" "git commit --quiet -am change; task-deps pull"
refused "a lock file that is a link" "$lock is a link" "git reset --quiet --hard; ln -sf x $lock; git add $lock; task-deps use"
refused "a path that sha256sum writes in another form" "a path has a character" \
  "git reset --quiet --hard; mkdir 'a\\b'; cp $manifest 'a\\b/'; git add .; git commit --quiet -m path; task-deps pull"
in_repo "git reset --quiet --hard HEAD~1"
refused "a store that is not there" "the download of .* failed" 'git reset --quiet --hard HEAD~1; TASK_DEPS_URL=http://access-proxy.test:1/ task-deps use'
refused "a login that is missing" "the store answered 401" 'TASK_DEPS_URL=http://access-proxy.test/repository/shop-deps/ task-deps use'
# A server that gives one archive for each name.
wrong='mkdir -p /tmp/wrong; touch /tmp/wrong/other; tar -cf /tmp/wrong.tar -C /tmp/wrong other
  python3 -c "
import http.server
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(open(\"/tmp/wrong.tar\", \"rb\").read())
http.server.HTTPServer((\"127.0.0.1\", 8000), Handler).serve_forever()" 2>/dev/null & trap "kill $!" EXIT
  until curl -s -o /dev/null http://127.0.0.1:8000; do sleep 0.1; done; export TASK_DEPS_URL=http://127.0.0.1:8000/'
refused "an archive of another stack" "has no directory $folder" "$wrong; task-deps use"
refused "lock files with another file" "files that are no lock files" "$wrong; task-deps pull"
in_repo "test -z \"\$(git status --porcelain)\"" || fail "a refused archive changed the repo"
echo "== $stack: task-deps pull gets the lock files and the packages"
in_repo "git ls-files | grep -F '${locks##*/}' | xargs git rm --quiet; git commit --quiet -m 'no lock files'; rm -rf /opt/deps/$folder
  if task-deps use 2>/tmp/out; then exit 1; fi; grep -q 'Git has no file' /tmp/out
  task-deps pull; test -d /opt/deps/$folder; git diff --cached --quiet HEAD~1; git diff --quiet; test -z \"\$(ls -A /opt/deps | grep new)\"" ||
  fail "pull did not give the lock files of the base commit"
docker rm -f "$run" >/dev/null

# Runs a script as user 64000 without a network, on a copy of the project. As in the sandbox, it can write to its work
# directory and /dev/shm only.
offline() {
  docker run --rm --name "$run-build" --network none --user 64000:64000 --cap-drop ALL --security-opt no-new-privileges \
    --read-only --tmpfs /work:exec,mode=1777 -v "$run-deps:/opt/deps:ro" -v "$run-store:/store:ro" \
    -e HOME=/work/home -e TMPDIR=/work/tmp --entrypoint bash "$IMAGE" -euo pipefail -c '
      . /usr/local/share/task-agent/stack.sh
      mkdir "$HOME" "$TMPDIR"; cp -r /store/project /work/src; cd /work/src
      '"$1"
}
echo "== $stack: the tools run, and the wrappers give the exit code of the command"
offline 'opencode --version; git --version; python3 --version; chromium --version; chromedriver --version
  setpriv --help | grep -q landlock-rule; setpriv --help | grep -q seccomp-filter; '"$tools"'
  status=0; task-postgres sh -c "psql -tAc \"SELECT 40 + 2\" postgres; psql -tAc \"SELECT 42\" \"\$DATABASE_URL\"; exit 7" >../out || status=$?
  test "$status" = 7; test "$(cat ../out)" = "$(printf "42\n42")"
  if pg_isready -q -h 127.0.0.1; then echo "the server still runs"; exit 1; fi
  test -z "$(find "$TMPDIR" -name "tmp.*")"
  if task-sqlserver true 2>../out; then exit 1; fi; grep -q "/opt/mssql is absent" ../out' || fail "a tool"
echo "== $stack: the project builds and passes its tests offline"
offline "task-postgres bash -euc '$build'" || fail "the offline build"

echo "== $stack: a changed package fails the build"
docker run --rm --user root -v "$run-deps:/opt/deps" --entrypoint bash "$IMAGE" -euc '
  file=$(find /opt/deps -type f -name "${1:-*}" | sort | head -1); test -n "$file"; echo x >>"$file"' sh "$changed"
if offline "$build" >"$work/changed" 2>&1; then fail "the build took a changed package"; fi
grep -E "$says" "$work/changed" | head -3 | grep . || { tail -20 "$work/changed" >&2; fail "the build says something else"; }
echo "task-agent-$stack: ok"
