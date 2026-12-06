# The workspace image of an OpenCode session: OpenCode and the tools that the
# agent runs. The entrypoint writes the OpenCode config from the environment and
# starts the server with its web UI on port 4096, or on OPENCODE_PORT.
#
# It builds on the upstream OpenCode image, which is Alpine with a musl build of
# OpenCode. kubectl and glab come from their upstream images as static binaries.
# Renovate updates the tag and the digest of each image together. The Alpine
# packages follow the base image and are not pinned, because Alpine removes old
# package versions from its mirrors.

FROM registry.k8s.io/kubectl:v1.37.3@sha256:82f06779a0dcd86225ffdb96c005418b9716093a39907a5ecf686d7a22e6b788 AS kubectl
FROM registry.gitlab.com/gitlab-org/cli:v1.135.0@sha256:66dd4726c935ff501ccb8d2b8aa87c88964fd5196e9b96e476c14f58952c9d2e AS glab

FROM ghcr.io/anomalyco/opencode:2.4.5@sha256:43f16071bfdb76c734c30d9b93d56cbfd6702846f821ac28ada5d2dc386ba15a
LABEL org.opencontainers.image.source="https://github.com/bbaliyan/kube-ai-agents" \
      org.opencontainers.image.description="OpenCode with git, ripgrep, jq, pdftotext, glab and kubectl" \
      org.opencontainers.image.licenses="Apache-2.0"

RUN apk add --no-cache ca-certificates git jq poppler-utils ripgrep \
 && adduser -D -u 10001 -h /home/opencode opencode \
 && install -d -o 10001 -g 10001 /workspace
COPY --from=kubectl /bin/kubectl /usr/local/bin/kubectl
COPY --from=glab /usr/bin/glab /usr/local/bin/glab
COPY --chmod=0755 entrypoint.sh /usr/local/bin/opencode-agent

USER 10001:10001
ENV HOME=/home/opencode
WORKDIR /workspace
EXPOSE 4096
ENTRYPOINT ["opencode-agent"]
