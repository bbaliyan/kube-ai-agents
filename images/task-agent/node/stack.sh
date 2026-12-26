# shellcheck shell=sh
# The settings of npm: no checks for updates, no requests that an install does not need, and no download of a browser
# by a package. The entrypoint reads this file, and the shell of OpenCode gets the variables.
export NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_AUDIT=false NPM_CONFIG_FUND=false
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 PUPPETEER_SKIP_DOWNLOAD=1
