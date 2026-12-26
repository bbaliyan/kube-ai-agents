# shellcheck shell=sh
# Points Maven at the package repository of the task. The entrypoint reads this file, and the shell of OpenCode gets the
# variables. TASK_PACKAGE_URLS holds the URL of one hosted Maven repository, because Maven uses one mirror for a repository.
export JAVA_HOME=/opt/java/openjdk
if [ -n "${TASK_PACKAGE_URLS:-}" ]; then
  # The settings file reads TASK_PACKAGE_URLS. The Maven wrapper of a repo gets its Maven from the same place, and sends
  # its login after a 401.
  export MAVEN_ARGS="--global-settings /usr/local/share/task-agent/maven-settings.xml"
  export MVNW_REPOURL="${TASK_PACKAGE_URLS%/}" MVNW_USERNAME=placeholder MVNW_PASSWORD=placeholder
fi
