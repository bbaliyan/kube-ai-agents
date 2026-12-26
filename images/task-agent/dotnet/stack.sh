# shellcheck shell=sh
# Points NuGet at the package repositories of the task. The entrypoint reads this file, and the shell of OpenCode gets
# the variables. TASK_PACKAGE_URLS holds the URL of each hosted NuGet repository, separated by spaces.
#
# NuGet cannot send a login with its first request. The access proxy answers 401 and asks for one, and NuGet sends this
# placeholder. The egress gateway replaces it.
export DOTNET_CLI_TELEMETRY_OPTOUT=1 TESTINGPLATFORM_TELEMETRY_OPTOUT=1 DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE=1
export DOTNET_SKIP_WORKLOAD_INTEGRITY_CHECK=1
export DOTNET_NOLOGO=1 DOTNET_GENERATE_ASPNET_CERTIFICATE=false NUGET_XMLDOC_MODE=skip
if [ -n "${TASK_PACKAGE_URLS:-}" ]; then
  # MSBuild reads this property from the environment. With it, a restore reads no nuget.config of the repo.
  export RestoreConfigFile="$HOME/.nuget/NuGet/NuGet.Config"
  mkdir -p "${RestoreConfigFile%/*}"
  sources="" credentials="" number=0
  for url in $TASK_PACKAGE_URLS; do
    number=$((number + 1))
    # The way to the proxy is http inside the cluster. NuGet refuses that without allowInsecureConnections.
    sources="$sources<add key=\"task-$number\" value=\"${url}v3/index.json\" allowInsecureConnections=\"true\" />"
    credentials="$credentials<task-$number><add key=\"Username\" value=\"placeholder\" /><add key=\"ClearTextPassword\" value=\"placeholder\" /></task-$number>"
  done
  printf '<configuration><packageSources><clear />%s</packageSources><packageSourceCredentials>%s</packageSourceCredentials></configuration>\n' \
    "$sources" "$credentials" >"$RestoreConfigFile"
fi
