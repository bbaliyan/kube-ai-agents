# The workspace image of a task: OpenCode, Git and the tools of one stack. The
# entrypoint clones the repo at the base commit of the task and starts OpenCode.
#
# The stage base holds what every stack needs. Each stack is one more stage on
# base, with its tools and nothing else, and one image: task-agent-<stage>. Python
# is the last stage, so it is the default, and its image is task-agent. The other
# stacks share the stage services, so a node pulls the database and the browser once.
#
# The base is Debian, because some tools of a stack expect glibc. OpenCode is the
# glibc build of the version in images/opencode-agent. A test compares the two.
# Renovate cannot update the checksums, so change the version and both checksums
# together. The Debian packages follow the base image and are not pinned, because
# Debian removes old package versions from its mirrors.

FROM python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS python-upstream
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv
FROM mcr.microsoft.com/dotnet/sdk:10.0@sha256:20ea3ff66cb468380b277c332b64cf816a385e44179a11f43fbd9385de4b0f60 AS dotnet-upstream
FROM node:26-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS node-upstream
FROM maven:3.10.3-eclipse-temurin-25-noble@sha256:e865923b6f843aadcfbb825fddd300663cbfac4cb689925f200ce20e061090a8 AS java-upstream

FROM scratch AS opencode-amd64
ADD --checksum=sha256:66c939505a2f03124afbe472501be419ab12c41458563ae09932c8bc6aa5072e \
  https://github.com/anomalyco/opencode/releases/download/v2.6.6/opencode-linux-x64.tar.gz /opencode.tar.gz
FROM scratch AS opencode-arm64
ADD --checksum=sha256:503b9673ef2d38ff0ac9253388b9eb51a239d7d11af2fc8388d9872e0a67bba2 \
  https://github.com/anomalyco/opencode/releases/download/v2.6.6/opencode-linux-arm64.tar.gz /opencode.tar.gz
ARG TARGETARCH
FROM opencode-${TARGETARCH} AS opencode

FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS base
LABEL org.opencontainers.image.source="https://github.com/bbaliyan/kube-ai-agents" \
      org.opencontainers.image.licenses="Apache-2.0"
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git jq patch procps ripgrep \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --user-group --create-home agent \
 && install -d -o agent -g agent /workspace /etc/opencode /usr/local/share/task-agent
RUN --mount=from=opencode,target=/release tar -xzf /release/opencode.tar.gz -C /usr/local/bin --no-same-owner opencode
COPY --chmod=0755 entrypoint.sh /usr/local/bin/task-agent
COPY --chmod=0755 update-bundle.sh /usr/local/share/task-agent/update-bundle
COPY opencode/plugins /etc/opencode/plugins
COPY --chown=agent:agent opencode/AGENTS.md /home/agent/.config/opencode/AGENTS.md
USER 10001:10001
ENV HOME=/home/agent
WORKDIR /workspace
EXPOSE 4096
ENTRYPOINT ["task-agent"]

# PostgreSQL, Chromium and the archive of the packages, for each stack but Python.
# User 64000 runs the build of a branch in the sandbox of the pipeline, which needs
# setpriv and unshare of the base and python3. initdb needs a name for its user.
FROM base AS services
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium chromium-driver postgresql-17 python3 \
 && rm -rf /var/lib/apt/lists/* /var/lib/postgresql/17 \
 && useradd --uid 64000 --user-group --no-create-home sandbox \
 && install -d -o agent -g agent /opt/deps
COPY --chmod=0755 services/task-deps services/task-postgres services/task-sqlserver /usr/local/bin/
COPY services/settings.sh /usr/local/share/task-agent/settings.sh
RUN --mount=source=services,target=/services cat /services/AGENTS.md >>/home/agent/.config/opencode/AGENTS.md

# The entrypoint reads stack.sh of the stack, which holds the settings of its tools.
FROM services AS dotnet
ENV TASK_STACK=dotnet
LABEL org.opencontainers.image.description="The workspace of a task: OpenCode, Git and the .NET SDK"
USER root
# The libraries that .NET loads at run time: ICU, Kerberos and OpenSSL.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgssapi-krb5-2 libicu76 libssl3t64 libstdc++6 tzdata zlib1g \
 && rm -rf /var/lib/apt/lists/*
COPY --from=dotnet-upstream /usr/share/dotnet /usr/share/dotnet
COPY dotnet/stack.sh /usr/local/share/task-agent/stack.sh
RUN ln -s /usr/share/dotnet/dotnet /usr/share/dotnet/dnx /usr/local/bin/ && dotnet --list-sdks
USER 10001:10001

FROM services AS node
ENV TASK_STACK=node
LABEL org.opencontainers.image.description="The workspace of a task: OpenCode, Git and Node with npm"
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 libstdc++6 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=node-upstream /usr/local/bin/ /usr/local/bin/
COPY --from=node-upstream /usr/local/lib/node_modules/ /usr/local/lib/node_modules/
COPY --from=node-upstream /usr/local/LICENSE /usr/local/share/doc/node/LICENSE
COPY node/stack.sh /usr/local/share/task-agent/stack.sh
RUN rm /usr/local/bin/docker-entrypoint.sh && node --version && npm --version
USER 10001:10001

FROM services AS java
ENV TASK_STACK=java
LABEL org.opencontainers.image.description="The workspace of a task: OpenCode, Git and a JDK with Maven"
USER root
# Java draws text with the fonts of the system, also without a screen.
RUN apt-get update \
 && apt-get install -y --no-install-recommends fontconfig \
 && rm -rf /var/lib/apt/lists/*
COPY --from=java-upstream /opt/java/openjdk /usr/lib/jvm/temurin
COPY --from=java-upstream /usr/share/maven /usr/share/maven
COPY java/stack.sh /usr/local/share/task-agent/stack.sh
RUN ln -s /usr/lib/jvm/temurin/bin/* /usr/share/maven/bin/mvn /usr/local/bin/ && mvn --version
USER 10001:10001

FROM base AS python
LABEL org.opencontainers.image.description="The workspace of a task: OpenCode, Git and Python with pip and uv"
USER root
# The libraries that the Python of the upstream image links to.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libbz2-1.0 libdb5.3t64 libffi8 libgdbm6t64 liblzma5 libncursesw6 libreadline8t64 libsqlite3-0 libssl3t64 libuuid1 libzstd1 zlib1g \
 && rm -rf /var/lib/apt/lists/*
COPY --from=python-upstream /usr/local/ /usr/local/
COPY --from=uv /uv /uvx /usr/local/bin/
COPY python/stack.sh /usr/local/share/task-agent/stack.sh
RUN ldconfig && python3 -c "import bz2, ctypes, curses, dbm.gnu, lzma, readline, sqlite3, ssl, uuid, zlib"
USER 10001:10001
