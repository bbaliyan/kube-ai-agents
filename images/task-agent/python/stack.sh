# shellcheck shell=sh
# Points pip and uv at the package repositories of the task. The entrypoint reads this file, and the shell of OpenCode
# gets the variables. TASK_PACKAGE_URLS holds the URL of each hosted Python repository, separated by spaces.
#
# The access proxy accepts a request only when it carries an Authorization header, and pip and uv do not wait for a 401
# when the URL holds a user. The egress gateway replaces the placeholder.
export PIP_DISABLE_PIP_VERSION_CHECK=1 UV_PYTHON_DOWNLOADS=never
indexes=""
for url in ${TASK_PACKAGE_URLS:-}; do
  indexes="$indexes ${url%%://*}://placeholder:placeholder@${url#*://}simple/"
done
# shellcheck disable=SC2086 # One word for each index.
set -- $indexes
if [ $# -gt 0 ]; then
  export PIP_INDEX_URL="$1" UV_DEFAULT_INDEX="$1"
  # The way to the proxy is http inside the cluster. pip refuses that without the name of the host.
  host="${1#*@}"
  export PIP_TRUSTED_HOST="${host%%/*}"
  shift
  [ $# -eq 0 ] || export PIP_EXTRA_INDEX_URL="$*" UV_INDEX="$*"
fi
