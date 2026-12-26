# Every check lives here. The CI workflow only sets up the environment and
# calls a target, so a run on a laptop matches a run on GitHub.
#
# Run inside the kube-devenv image. Values arrive as Make variables:
#   BASE_REF  commit the branch started from; empty skips commit-messages
#   PLATFORM  target platform of image-<name>, such as linux/arm64; empty builds for this host
#   REGISTRY  registry path of publish-<name>, such as ghcr.io/<owner>/kube-ai-agents
#   TAG       tag of publish-<name>
#
# <name> is a directory of images/, or task-agent-<stack> for another stack than Python. The targets image-<name>, test-image-<name>,
# test-images, test-shim, test-access-proxy, test-task-gate, test-packages and publish-<name> need Docker. Run them on the host, or with the
# Docker of the Dev box.

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c

CHECKS   ?= /usr/share/kube-devenv/checks
BASE_REF ?= $(shell git rev-parse --verify --quiet origin/main)
PLATFORM ?=
REGISTRY ?=
TAG      ?=
# The stages of images/task-agent that are an image of their own. Python is the image task-agent.
STACKS   := dotnet node java
STACK_IMAGES := $(addprefix task-agent-,$(STACKS))
IMAGES   := $(notdir $(wildcard images/*)) $(STACK_IMAGES)
# The arguments of a build of the image $(1): its directory and, for a stack, its stage.
build_of = $(if $(filter $(STACK_IMAGES),$(1)),--target $(1:task-agent-%=%) images/task-agent,images/$(1))
export REQUIRE_SIGNOFF := 0

.PHONY: test-commit test-fast hooks lint-yaml lint-pipelines lint-tofu lint-renovate lint-images secrets commit-messages charts test-charts test-scripts test-images test-shim test-access-proxy test-task-gate test-integration test-integration-agent-task test-integration-task-gate test-integration-gitlab test-packages publish

test-commit: test-fast lint-yaml lint-pipelines lint-tofu lint-renovate lint-images charts test-charts test-scripts commit-messages

test-fast: secrets

hooks:
	git config core.hooksPath .githooks

# The charts are found on disk, at any depth, so a chart that is added or moved cannot be left out of a check.
# The layout and the reason for each directory are in the README, "Charts".
PARENT_CHART := charts/stack/ai-agents
CHARTS       := $(sort $(patsubst %/Chart.yaml,%,$(shell find charts -name Chart.yaml)))
UNIT_CHARTS  := $(foreach chart,$(CHARTS),$(if $(wildcard $(chart)/tests/*_test.yaml),$(chart)))
YAML_FILES   := $(shell find charts \( -name Chart.yaml -o -name values.yaml -o -path '*/tests/*.yaml' \) | sort) $(wildcard tests/values/*/*.yaml)

lint-yaml:
	yamllint -d '{extends: relaxed, rules: {line-length: disable}}' .github/workflows renovate.json examples pipelines $(YAML_FILES)

# Lint every chart and validate what it renders. Argo CD, External Secrets and Prometheus own most of the
# kinds, and no catalog has a schema for all of them, so a missing schema is skipped.
# The tool finds every Chart.yaml under charts/. The test values of each chart are in tests/values/<chart directory>/
# (HELM_VALUES_ROOT, an absolute path because the script runs in the chart directory). The chart agent needs the values
# that the parent gives it, so tests/render.sh also renders each child with the values of its Application. The parent is
# rendered with each example too.
charts: export KUBECONFORM_IGNORE_MISSING_SCHEMAS = 1
charts: export HELM_VALUES_ROOT = $(CURDIR)/tests/values
charts:
	$(CHECKS)/helm-kubeconform.sh charts
	for example in examples/*.yaml; do \
		helm lint $(PARENT_CHART) --values $$example; \
		helm template $(PARENT_CHART) --values $$example | kubeconform -strict -summary -ignore-missing-schemas; \
	done

# What the charts render, as declared tests (helm-unittest).
test-charts:
	helm unittest $(UNIT_CHARTS)

# What the charts hand to each other: the parent, the stack and the agents. The idle suspend script runs
# against stubs of kubectl-ate and curl (bash and jq are in the kube-devenv image).
test-scripts:
	python3 -m unittest discover -s tests
	bash charts/services/idle-suspend/tests/idle_suspend_test.sh
	bash charts/services/idle-suspend/tests/task_suspend_test.sh
	tests/render.sh

# The pipelines of pipelines/ are checked against the CI schema of one GitLab release. gitlab.com limits the requests of
# shared CI runners, so the file comes from the public mirror of GitLab through a CDN. The checksum proves the content.
GITLAB_SCHEMA        := https://cdn.jsdelivr.net/gh/gitlabhq/gitlabhq@v18.11.0/app/assets/javascripts/editor/schema/ci.json
GITLAB_SCHEMA_SHA256 := fe7dcbabd9e0b441b59395a335d5cd480a770b90d9707f2511969a1564066a53

lint-pipelines:
	$(CHECKS)/pipeline-lint.sh .
	curl -sSfL --retry 3 $(GITLAB_SCHEMA) | python3 tests/pipelines/lint.py $(GITLAB_SCHEMA_SHA256)

lint-tofu:
	tofu fmt -check -recursive -diff tofu
	tofu fmt -check -recursive -diff tests/gitlab
	for root in tests/gitlab tests/gitlab/late tests/gitlab/people; do \
		tofu -chdir=$$root init -backend=false -input=false >/dev/null; \
		tofu -chdir=$$root validate; \
	done

lint-renovate:
	python3 -c "import json; json.load(open('renovate.json'))"

# The entrypoint runs in the busybox sh of Alpine, so it must parse as POSIX sh.
lint-images:
	sh -n images/opencode-agent/entrypoint.sh
	sh -n images/task-agent/entrypoint.sh
	shellcheck images/opencode-agent/entrypoint.sh images/task-agent/*.sh images/task-agent/*/*.sh images/task-agent/services/task-postgres images/task-agent/services/task-sqlserver images/task-tools/task-tools tests/images/*.sh tests/shim.sh tests/access-proxy/run.sh tests/gitlab/run.sh tests/task-gate/run.sh tests/kind/*.sh tests/packages/*.sh

# Builds one image for the platform of this host, or for PLATFORM. Nothing is pushed.
image-%:
	docker build $(if $(PLATFORM),--platform $(PLATFORM)) --tag "$*:local" $(call build_of,$*)

# Builds one image and runs its smoke test, tests/images/<name>.sh.
test-image-%: image-%
	IMAGE="$*:local" bash tests/images/$*.sh

$(addprefix test-image-,$(STACK_IMAGES)): test-image-task-agent-%: image-task-agent-%
	IMAGE="task-agent-$*:local" bash tests/images/task-agent-stack.sh $*

test-images: $(addprefix test-image-,$(IMAGES)) test-shim test-access-proxy test-task-gate

# Runs the webhook shim in Docker with the config of the chart. Needs helm too.
test-shim:
	tests/shim.sh

# Runs the access proxy and the model gateway in Docker with the config of the charts. Needs helm, git and jq too.
test-access-proxy:
	tests/access-proxy/run.sh

# Runs the gate of the task agents and OpenCode in Docker, with Chromium and a hostile actor.
test-task-gate: image-session-gate image-opencode-agent
	docker build --tag task-gate-test:local tests/task-gate
	GATE_IMAGE=session-gate:local OPENCODE_IMAGE=opencode-agent:local TEST_IMAGE=task-gate-test:local tests/task-gate/run.sh

# The API server of a kind cluster refuses a bad task record. Needs Docker, kubectl, helm, jq and curl.
test-integration-agent-task:
	tests/kind/run.sh tests/kind/agent-task.sh

# The user header, the senders of each port and the Role of the chart task-gate on a kind cluster with Traefik.
test-integration-task-gate:
	tests/kind/run.sh tests/kind/task-gate.sh

test-integration: test-integration-agent-task test-integration-task-gate

# The OpenTofu module against a real GitLab. Needs Docker, tofu and curl, and about 4 GB of memory.
test-integration-gitlab:
	tests/gitlab/run.sh

# The packages of a sample project for each stack, with the real package managers. Needs Docker and the public registries.
test-packages: image-task-tools $(addprefix image-,$(STACK_IMAGES))
	tests/packages/run.sh

publish: $(addprefix publish-,$(IMAGES))

# Pushes one multi-arch image and prints its digest. CI runs it on main only.
publish-%:
	@test -n "$(REGISTRY)" || { echo "REGISTRY must be set" >&2; exit 1; }
	@test -n "$(TAG)" || { echo "TAG must be set" >&2; exit 1; }
	docker buildx build --platform linux/amd64,linux/arm64 --push --tag "$(REGISTRY)/$*:$(TAG)" --metadata-file "/tmp/publish-$*.json" $(call build_of,$*)
	@echo "Published $(REGISTRY)/$*:$(TAG)"
	@echo "Digest: $$(python3 -c "import json; print(json.load(open('/tmp/publish-$*.json'))['containerimage.digest'])")"

secrets:
	$(CHECKS)/secrets.sh .

commit-messages:
	$(CHECKS)/commit-messages.sh "$(BASE_REF)"
