# shellcheck shell=sh
# The settings of Java. Maven runs offline, reads its artifacts from /opt/deps and verifies each one with the checksums of
# the repo. These settings win over .mvn/maven.config. Java reads neither HOME nor TMPDIR, so it gets both as properties.
# The entrypoint reads this file, and the shell of OpenCode gets the variables.
# shellcheck source=/dev/null
. /usr/local/share/task-agent/settings.sh
export JAVA_HOME=/usr/lib/jvm/temurin
export JAVA_TOOL_OPTIONS="-Duser.home=$HOME -Djava.io.tmpdir=${TMPDIR:-/tmp}"
checksums=-Daether.artifactResolver.postProcessor.trustedChecksums
source=-Daether.trustedChecksumsSource.summaryFile
# Maven replaces the variable in the last line.
# shellcheck disable=SC2016
export MAVEN_ARGS="--offline -Dmaven.repo.local.tail=/opt/deps/m2
  $checksums=true $checksums.checksumAlgorithms=SHA-256 $checksums.failIfMissing=true $checksums.record=false
  $source=true $source.originAware=false $source.basedir="'${session.rootDirectory}/.mvn/checksums'
unset checksums source
