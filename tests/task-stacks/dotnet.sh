# shellcheck shell=sh disable=SC2034,SC2154
# The test of the stack dotnet, for run.sh. fill and build run in the image, in the sample project.
format=nuget
# The least number of requests that get a package or its versions.
packages=20
# The paths that a client asks for without a login first: all of NuGet.
login_after_401='.'
refused_requests='GET v3/search
GET v3/search?q=json
GET v3/autocomplete
GET v2/
GET v2/Packages
GET v3/flatcontainer/newtonsoft.json/13.0.4/newtonsoft.json.nuspec
GET v3/flatcontainer/../../../npm/task-npm/ms
PUT api/v2/package
DELETE api/v2/package/newtonsoft.json/13.0.4'

fill() {
  dotnet restore
  for package in "$HOME"/.nuget/packages/*/*/*.nupkg; do
    curl -fsS -u "$LOGIN" -X PUT -F "package=@$package" "$STORE/api/v2/package"
  done
}

build() {
  dotnet test
  # The latest version, which needs the list of the versions.
  dotnet add Shop package Newtonsoft.Json
  dotnet package list --outdated --config "$RestoreConfigFile"
}
