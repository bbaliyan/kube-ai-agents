# The tools of the task pipelines: git, kubectl, kubectl-ate and one Python program with a command for each step. The control project of the
# pipelines is not trusted, so the code of a step lives here, pinned by digest, and no job checks anything out.
#
# The libraries come from Debian, which patches them. They follow the base image and are not pinned, because Debian
# removes old package versions from its mirrors. kubectl-ate must match the Agent Substrate of the cluster. To change it,
# change both URLs and both checksums together.

FROM registry.k8s.io/kubectl:v1.37.3@sha256:82f06779a0dcd86225ffdb96c005418b9716093a39907a5ecf686d7a22e6b788 AS kubectl

FROM scratch AS ate-amd64
ADD --checksum=sha256:249ad8d16424c61bc03a941f47212de70288a212407b95084d058532bced320e --chmod=755 https://github.com/agent-substrate/substrate/releases/download/v1.1.0/kubectl-ate-linux-amd64 /kubectl-ate

FROM scratch AS ate-arm64
ADD --checksum=sha256:82f06112165fc7256b7721fbced6b10bce70caa815ff6e85c4d34e52cc0aeca0 --chmod=755 https://github.com/agent-substrate/substrate/releases/download/v1.1.0/kubectl-ate-linux-arm64 /kubectl-ate

# Another architecture has no stage, so its build fails.
FROM ate-${TARGETARCH} AS ate

FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
LABEL org.opencontainers.image.source="https://github.com/bbaliyan/kube-ai-agents" \
      org.opencontainers.image.description="Starts, publishes and cleans up the tasks of the agent type task" \
      org.opencontainers.image.licenses="Apache-2.0"

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates git python3 python3-cryptography python3-jwt python3-seccomp \
 && rm -rf /var/lib/apt/lists/*
COPY --from=kubectl /bin/kubectl /usr/local/bin/kubectl
COPY --from=ate /kubectl-ate /usr/local/bin/kubectl-ate
COPY __main__.py /usr/local/lib/task-tools/
COPY task_tools /usr/local/lib/task-tools/task_tools
COPY --chmod=0755 task-tools /usr/local/bin/task-tools

USER 65532:65532
ENV HOME=/tmp
