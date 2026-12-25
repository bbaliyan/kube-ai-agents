# The tools of the task pipelines: git and one Python program with a command for each step. The control project of the
# pipelines is not trusted, so the code of a step lives here, pinned by digest, and no job checks anything out.
#
# The libraries come from Debian, which patches them. They follow the base image and are not pinned, because Debian
# removes old package versions from its mirrors.

FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
LABEL org.opencontainers.image.source="https://github.com/bbaliyan/kube-ai-agents" \
      org.opencontainers.image.description="Starts, publishes and cleans up the tasks of the agent type task" \
      org.opencontainers.image.licenses="Apache-2.0"

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates git python3 python3-seccomp \
 && rm -rf /var/lib/apt/lists/*
COPY task_tools /usr/local/lib/task-tools/task_tools
COPY --chmod=0755 task-tools /usr/local/bin/task-tools

USER 65532:65532
ENV HOME=/tmp
