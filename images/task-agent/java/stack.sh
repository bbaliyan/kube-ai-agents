# shellcheck shell=sh
# The settings of Java. Maven runs offline and reads its artifacts from /opt/deps. Java takes the home directory from
# /etc/passwd and not from HOME, so Maven needs the path of its own repository. The entrypoint reads this file, and the
# shell of OpenCode gets the variables.
# shellcheck source=/dev/null
. /usr/local/share/task-agent/settings.sh
export JAVA_HOME=/usr/lib/jvm/temurin
export MAVEN_ARGS="--offline -Dmaven.repo.local=$HOME/.m2/repository -Dmaven.repo.local.tail=/opt/deps/m2"
