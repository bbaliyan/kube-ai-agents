# The workspace image of a task: OpenCode, Git and the tools of one stack. The
# entrypoint clones the repo at the base commit of the task and starts OpenCode.
#
# The stage base holds what every stack needs. The last stage holds the tools of
# the stack and nothing else, so another stack is one more stage on base.
#
# The base is Debian, because some tools of a stack expect glibc. OpenCode is the
# glibc build of the version in images/opencode-agent. A test compares the two.
# Renovate cannot update the checksums, so change the version and both checksums
# together. The Debian packages follow the base image and are not pinned, because
# Debian removes old package versions from its mirrors.

FROM python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS python-upstream
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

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

# The stack: Python with pip and uv. The entrypoint reads stack.sh, which points the package managers at the registry.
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
