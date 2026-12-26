# shellcheck shell=sh
# The settings that the stacks with a database and a browser share. Their stack.sh reads this file.
# CHROME_BIN is the browser of the image, so no package downloads one. TASK_SANDBOX tells a test that no container can start.
export CHROME_BIN=/usr/bin/chromium PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium TASK_SANDBOX=1
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 PUPPETEER_SKIP_DOWNLOAD=1
