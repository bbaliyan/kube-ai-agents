# The servers of a task for a test: a Git host with the sample project, a package repository and a model.
FROM python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
# What the sample project needs to build and to run its tests. uv resolves for each platform, so colorama is here too.
RUN pip download --quiet --only-binary :all: --dest /srv/packages setuptools==80.9.0 pytest==8.4.2 colorama==0.4.6
COPY project /srv/project
COPY server.py /server.py
RUN git config --global init.defaultBranch main \
 && git config --global user.name test && git config --global user.email test@example.test \
 && git init --quiet /tmp/work && cp -a /srv/project/. /tmp/work && cd /tmp/work \
 && git add -A && git commit --quiet -m base && git commit --quiet --allow-empty -m later \
 && git clone --quiet --bare /tmp/work /srv/git/group/shop.git \
 && git rev-parse HEAD~1 >/srv/base \
 && git clone --quiet --bare /tmp/work /srv/git/group/default-task.git \
 && git -C /srv/git/group/default-task.git branch -m main task \
 && ln -s /srv/stack/git /srv/git/group/stack.git
CMD ["python3", "-u", "/server.py"]
