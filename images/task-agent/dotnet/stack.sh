# shellcheck shell=sh
# The settings of .NET: no telemetry, no checks for updates, and packages from /opt/deps only. MSBuild reads the last three
# as properties. The entrypoint reads this file, and the shell of OpenCode gets the variables.
# shellcheck source=/dev/null
. /usr/local/share/task-agent/settings.sh
export DOTNET_CLI_TELEMETRY_OPTOUT=1 TESTINGPLATFORM_TELEMETRY_OPTOUT=1
export DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE=1 DOTNET_SKIP_WORKLOAD_INTEGRITY_CHECK=1
export DOTNET_NOLOGO=1 DOTNET_GENERATE_ASPNET_CERTIFICATE=false NUGET_XMLDOC_MODE=skip
export RestoreSources=/opt/deps/nuget RestoreLockedMode=true NuGetAudit=false
