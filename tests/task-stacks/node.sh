# shellcheck shell=sh disable=SC2034
# The test of the stack node, for run.sh. fill and build run in the image, in the sample project.
format=npm
# The least number of requests that get a package or its versions.
packages=5
login_after_401=''
refused_requests='GET -/whoami
GET -/ping
GET -/v1/search?text=ms
GET -/npm/v1/tokens
GET -/package/ms/dist-tags
GET ms/2.1.3
GET @types/node
GET ms/-/../../../../maven/task-maven/a
POST -/npm/v1/security/advisories/bulk
PUT ms
DELETE ms/-rev/1'

fill() {
  npm ci --ignore-scripts
  printf '//%s/:_auth=%s\n' "${STORE#*://}" "$(printf %s "$LOGIN" | base64)" >"$HOME/.npmrc"
  mkdir /tmp/packages
  jq -r '.packages | to_entries[] | select(.key != "") | .value.resolved' package-lock.json | while read -r url; do
    (cd /tmp/packages && curl -fsSO "$url")
  done
  for package in /tmp/packages/*.tgz; do npm publish --ignore-scripts --registry "$STORE/" "$package"; done
}

build() {
  # The lockfile and the .npmrc of the project name the public registry.
  npm ci
  npm run build
  npm test
  # A new resolution, which reads the document of each package.
  rm -r node_modules package-lock.json
  npm cache clean --force
  npm install
  npm view @types/node version
}
