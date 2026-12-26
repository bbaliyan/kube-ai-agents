"""Packages, step 3: runs the package manager on the approved list, to make the new lock files. It runs in the image of the
stack and has no credential.

Why a program: it proves that the request is the approved one, and that the lock files of the base commit are the ones that
the request names. The package manager runs in the sandbox of the consumer (TASK_RESOLVE_SANDBOX) with the network of the
pod, on a directory that holds only the project of the list step, these lock files and the settings of the registry.

Code of an approved Maven plugin can write to the output of the sandbox. So this step does not read the output. It hands
it to `fill`, which verifies the lock files in it.
"""

import os
import subprocess
import tempfile
from xml.sax.saxutils import escape

from . import request, settings
from .errors import Refused
from .log import say
from .npm import PUBLIC_REGISTRY
from .nuget import SOLUTION
from .package_files import MAX_LOCKS_BYTES, name_of, unpack_locks

OUTPUT = "resolve/output"
SHOWN_BYTES = 20_000
# The sandbox gets nothing else, because the variables of a job hold its token.
ENVIRONMENT = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}

# The lock files leave the sandbox as Base64 on its output, after the log of a tool that failed.
START = """
run() { "$@" >>"$TMPDIR/log" 2>&1 || { tail -c 1000000 "$TMPDIR/log"; exit 1; }; }
hand_over() { tar -cf - "$@" | base64; }
"""
SCRIPTS = {
    # npm writes the address of its registry into the lock file. The public one works for everybody, because npm replaces it.
    "node": f"""
run npm install --package-lock-only --ignore-scripts --no-audit --no-fund --no-update-notifier --logs-max=0
run sed -i "s#\\"resolved\\": \\"$REGISTRY/#\\"resolved\\": \\"{PUBLIC_REGISTRY}/#" package-lock.json
hand_over package-lock.json
""",
    # MSBuild gives the sockets of its other processes a place in /tmp, which the sandbox does not have.
    "dotnet": f"""
export DOTNET_CLI_HOME="$HOME" DOTNET_NOLOGO=1 DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_GENERATE_ASPNET_CERTIFICATE=false
export NUGET_XMLDOC_MODE=skip NuGetAudit=false
run dotnet restore {SOLUTION} --use-lock-file --configfile task-nuget.config -m:1
hand_over $(find . -name packages.lock.json)
""",
    # The lock file of the base holds lines of old packages, and Maven would keep them. `fill` compares the two.
    "java": """
rm -rf .mvn
export JAVA_TOOL_OPTIONS="-Duser.home=$HOME -Djava.io.tmpdir=$TMPDIR"
checksums=-Daether.artifactResolver.postProcessor.trustedChecksums
source=-Daether.trustedChecksumsSource.summaryFile
run mvn -B -ntp -s task-settings.xml $checksums=true $checksums.checksumAlgorithms=SHA-256 $checksums.record=true \\
  $source=true $source.originAware=false "$source.basedir=$PWD/.mvn/checksums" \\
  org.apache.maven.plugins:maven-dependency-plugin:3.8.1:go-offline verify $(cat task-goals.txt)
run sort -u -k 2 -o .mvn/checksums/checksums.sha256 .mvn/checksums/checksums.sha256
hand_over .mvn/checksums/checksums.sha256
""",
}


def registry_settings(stack, url):
    if stack == "node":
        return {".npmrc": f"registry={url}/\n"}
    if stack == "java":
        mirror = f"<mirror><id>registry</id><mirrorOf>*</mirrorOf><url>{escape(url)}</url></mirror>"
        return {"task-settings.xml": f"<settings><mirrors>{mirror}</mirrors></settings>\n"}
    clear_text = ' allowInsecureConnections="true"' if url.startswith("http:") else ""
    source = f'<add key="registry" value="{escape(url)}"{clear_text} />'
    return {"task-nuget.config": f"<configuration><packageSources><clear />{source}</packageSources></configuration>\n"}


def write_files(directory, files):
    for path, content in files.items():
        place = os.path.join(directory, path)
        os.makedirs(os.path.dirname(place), exist_ok=True)
        with open(place, "xb") as file:
            file.write(content.encode() if isinstance(content, str) else content)


def main():
    found = request.read_approved_request()
    stack, registry = found["stack"], settings.registry_url()
    locks = unpack_locks(request.read_limited(request.LOCKS, 2 * MAX_LOCKS_BYTES), stack)
    if name_of(locks) != found["locks"]:
        raise Refused("the lock files of the base commit are not the ones of the request")
    # A project that the change removes or moves leaves its lock file behind.
    tool = request.TOOLS[stack]
    locks = {path: locks[path] for path in tool.lock_files(found["project"]) & set(locks)}
    sandbox = settings.text("TASK_RESOLVE_SANDBOX", pattern=r"[A-Za-z0-9 ._/=-]+").split()
    os.makedirs("resolve", exist_ok=True)
    with tempfile.TemporaryDirectory() as directory, open(OUTPUT, "wb") as output:
        write_files(directory, found["project"] | tool.extra_files(found["project"]) | locks | registry_settings(stack, registry))
        script = f"set -euo pipefail\nexport LC_ALL=C.UTF-8 REGISTRY='{registry}'\n{START}{SCRIPTS[stack]}"
        status = subprocess.run(
            [*sandbox, directory, "bash", "-c", script], env=ENVIRONMENT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT).returncode
    if status:
        with open(OUTPUT, "rb") as output:
            output.seek(max(0, os.path.getsize(OUTPUT) - SHOWN_BYTES))
            say(output.read().decode(errors="replace"))
        raise Refused(f"the package manager failed with the exit code {status}")
    say(f"The package manager made new lock files for {len(found['project'])} files of the approved list.")
