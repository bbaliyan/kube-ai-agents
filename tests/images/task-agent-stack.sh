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

# opposite:  settings of a project that say the opposite of the image.
# edit, stale: a manifest that changes without its lock file, and what the build then says.
# changed, says: a file of the archive that gets another content, and what the build then says.
case "$stack" in
  dotnet)
    folder=nuget locks='packages.lock.json' manifests='*.csproj Directory.Build.props'
    tools='dotnet --version'
    fill='dotnet restore --locked-mode --packages /tmp/packages; cp /tmp/packages/*/*/*.nupkg "$archive"'
    build='dotnet test -m:1 -p:RestoreLockedMode=true -p:RestorePackagesWithLockFile=true -p:RestoreSources=/opt/deps/nuget'
    opposite='sed -i "s#<RestorePackagesWithLockFile>true.*#<RestorePackagesWithLockFile>false</RestorePackagesWithLockFile><RestoreLockedMode>false</RestoreLockedMode><RestoreSources>https://example.test/</RestoreSources>#" Directory.Build.props
      grep -q example.test Directory.Build.props'
    edit='sed -i s/13.0.4/13.0.3/ Shop/Shop.csproj' stale='NU1004.*Newtonsoft.Json'
    changed='newtonsoft.json.*.nupkg' says='NU[0-9]+.*Newtonsoft.Json' ;;
  node)
    folder=npm locks='package-lock.json' manifests='package.json'
    tools='node --version; npm --version; test -s /usr/local/share/doc/node/LICENSE
      test "$(npm config get offline cache)" = "$(printf "offline=true\ncache=/opt/deps/npm")"'
    fill='npm ci --ignore-scripts --cache /tmp/cache; mkdir "$archive/_cacache"; mv /tmp/cache/_cacache/content-v2 "$archive/_cacache/"'
    build='npm ci; npm run build; npm test'
    opposite='printf "offline=false\ncache=/work/cache\n" >.npmrc; test "$(npm config get offline)" = true'
    edit='sed -i s/2.1.3/2.1.2/ package.json' stale='npmjs.org/ms failed: cache mode is .only-if-cached.'
    changed='' says='cached data for .* seems to be corrupted' ;;
  java)
    folder=m2 locks='.mvn/checksums/checksums.sha256' manifests='pom.xml'
    tools='java -version; mvn --version; test -x "$JAVA_HOME/bin/javac"'
    fill='export JAVA_HOME=/usr/lib/jvm/temurin; mvn -B -ntp -q -Dmaven.repo.local=/tmp/m2 -DskipTests verify
      mvn -B -ntp -q -Dmaven.repo.local=/tmp/m2 surefire:test -Dtest=CartTest
      cut -c67- .mvn/checksums/checksums.sha256 | tar -cf - -C /tmp/m2 -T - | tar -xf - -C "$archive"'
    build='mvn -B -ntp verify'
    opposite='printf -- "-Daether.artifactResolver.postProcessor.trustedChecksums=false\n-Dmaven.repo.local.tail=/work/other\n" >.mvn/maven.config'
    edit='sed -i s/42.7.8/42.7.7/ pom.xml' stale='in offline mode and the artifact org.postgresql:postgresql:.*42.7.7'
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
    # The base commit of the task is this commit.
    lock=$(name $(every $locks)); request=$(name $(every $manifests))-$lock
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
serves() {
  for _ in $(seq 120); do
    ! docker exec "$run" grep -qw serve /proc/1/cmdline 2>/dev/null || return 0
    sleep 0.5
  done
  fail "the server did not start"
}
serves
# Runs a script in the workspace with the variables that the shell of the agent has.
in_repo() {
  docker exec -w /workspace/repo "$run" bash -euo pipefail -c '
    while IFS= read -r -d "" variable; do export "$variable"; done </proc/1/environ
    test "$(id -u)" = 10001
    '"$1"
}
in_repo "test -d /opt/deps/$folder" || fail "the entrypoint did not get the packages"

echo "== $stack: the rules of task-deps"
docker create --name "$run-build" --network none --entrypoint python3 "$IMAGE" -B /tests/test_task_deps.py >/dev/null
docker cp -q "$tests/task-stacks" "$run-build:/tests"
docker start -a "$run-build" >"$work/rules" 2>&1 || { tail -40 "$work/rules" >&2; fail "a rule of task-deps"; }
docker rm "$run-build" >/dev/null

echo "== $stack: task-deps pull gets the lock files and the packages through the access proxy"
in_repo "git ls-files | grep -F '${locks##*/}' | xargs git rm --quiet; git commit --quiet -m 'no lock files'; rm -r /opt/deps/$folder
  task-deps pull; test -d /opt/deps/$folder; git diff --cached --quiet HEAD~1; git reset --quiet --hard HEAD~1" ||
  fail "pull did not give the lock files of the base commit"

echo "== $stack: a restart without the store"
docker rm -f "$run-servers" >/dev/null
restart() { # what the log must say
  docker restart --time 1 "$run" >/dev/null
  serves
  grep -q "$1" <<<"$(docker logs "$run" 2>&1)" || fail "the entrypoint does not say: $1"
}
restart 'the packages of these lock files are in .* already'
in_repo "for file in \$(git ls-files | grep -F '${locks##*/}'); do echo >>\$file; done; git commit --quiet -am change"
restart 'task-agent: the packages in /opt/deps are of other lock files'
in_repo "mv /opt/deps/$folder /tmp/"
restart 'task-agent: the packages in /opt/deps are absent'
in_repo "mv /tmp/$folder /opt/deps/"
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
  if task-sqlserver true 2>../out; then exit 1; fi; grep -q "/opt/mssql is absent" ../out
  # A signal stops the server and the command with its children, also one that ignores TERM.
  # Bash starts a background command that ignores INT.
  for signal in HUP:129 INT:130 TERM:143; do
    env --default-signal=INT task-postgres sh -c "trap : TERM; sleep 1000 & touch ../started; while :; do wait; done" &
    until [ -e ../started ]; do sleep 0.1; done
    kill -"${signal%:*}" $!; status=0; wait $! || status=$?
    test "$status" = "${signal#*:}"; rm ../started
    if pgrep "postgres|sleep"; then echo "a process still runs after ${signal%:*}"; exit 1; fi
  done
  test -z "$(find "$TMPDIR" -name "tmp.*")"
  task-postgres sh -c "touch ../started; sleep 1000" & until [ -e ../started ]; do sleep 0.1; done
  kill -KILL $!; if task-postgres true 2>../out; then exit 1; fi; grep -q "pkill postgres" ../out' || fail "a tool"
echo "== $stack: the project builds and passes its tests offline"
offline "task-postgres bash -euc '$build'" || fail "the offline build"

# breaks <what> <message> <script>: the build must fail with the message, in a project that says the opposite of the image.
breaks() {
  if offline "$opposite; $3; $build" >"$work/build" 2>&1; then fail "the build took $1"; fi
  grep -E "$2" "$work/build" | cut -c1-300 | head -2 | grep . || { tail -20 "$work/build" >&2; fail "$1: the build says something else"; }
}
echo "== $stack: a manifest without its lock file and a changed package fail the build"
breaks "a changed manifest" "$stale" "$edit"
docker run --rm --user root -v "$run-deps:/opt/deps" --entrypoint bash "$IMAGE" -euc '
  file=$(find /opt/deps -type f -not -name .name -name "${1:-*}" | sort | head -1); test -n "$file"; echo x >>"$file"' sh "$changed"
breaks "a changed package" "$says" :
echo "task-agent-$stack: ok"
