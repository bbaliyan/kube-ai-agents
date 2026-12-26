# shellcheck shell=sh
# The settings of npm: packages from /opt/deps only, no checks for updates and no log files, because the directory can be
# read-only. The entrypoint reads this file, and the shell of OpenCode gets the variables.
# shellcheck source=/dev/null
. /usr/local/share/task-agent/settings.sh
export NPM_CONFIG_CACHE=/opt/deps/npm NPM_CONFIG_OFFLINE=true NPM_CONFIG_LOGS_MAX=0
export NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_AUDIT=false NPM_CONFIG_FUND=false
