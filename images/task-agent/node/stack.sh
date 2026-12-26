# shellcheck shell=sh
# Points npm at the package repository of the task. The entrypoint reads this file, and the shell of OpenCode gets the
# variables. TASK_PACKAGE_URLS holds the URL of one hosted npm repository, because npm has one default registry.
#
# The access proxy accepts a request only when it carries an Authorization header. npm sends the login of ~/.npmrc with
# each request to the registry, the first one included. The egress gateway replaces the placeholder.
export NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_AUDIT=false NPM_CONFIG_FUND=false
if [ -n "${TASK_PACKAGE_URLS:-}" ]; then
  # A variable wins over the .npmrc of the repo. A lockfile holds the host that its writer used, so npm must replace it.
  export NPM_CONFIG_REGISTRY="$TASK_PACKAGE_URLS" NPM_CONFIG_REPLACE_REGISTRY_HOST=always
  printf '//%s:_auth=%s\n' "${TASK_PACKAGE_URLS#*://}" "$(printf placeholder:placeholder | base64)" >"$HOME/.npmrc"
fi
