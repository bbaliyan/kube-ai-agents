# shellcheck shell=sh
# The settings of Java. Playwright downloads no browser. The entrypoint reads this file, and the shell of OpenCode gets
# the variables.
export JAVA_HOME=/opt/java/openjdk PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
