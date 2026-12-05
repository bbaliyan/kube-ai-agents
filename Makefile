# Every check lives here. The CI workflow only sets up the environment and
# calls a target, so a run on a laptop matches a run on GitHub.
#
# Run inside the kube-devenv image. Values arrive as Make variables:
#   BASE_REF  commit the branch started from; empty skips commit-messages
#   PLATFORM  target platform of image-<name>, such as linux/arm64; empty builds for this host
#   REGISTRY  registry path of publish-<name>, such as ghcr.io/<owner>/kube-ai-agents
#   TAG       tag of publish-<name>
#
# <name> is a directory of images/. The targets image-<name>, test-image-<name>,
# test-images and publish-<name> need Docker. Run them on the host, or with the
# Docker of the Dev box.

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c

CHECKS   ?= /usr/share/kube-devenv/checks
BASE_REF ?= $(shell git rev-parse --verify --quiet origin/main)
PLATFORM ?=
REGISTRY ?=
TAG      ?=
IMAGES   := $(notdir $(wildcard images/*))
export REQUIRE_SIGNOFF := 0

.PHONY: test-commit test-fast hooks lint-yaml lint-pipelines lint-renovate lint-images secrets commit-messages charts test-charts test-scripts test-images publish

test-commit: test-fast lint-yaml lint-pipelines lint-renovate lint-images charts test-charts test-scripts commit-messages

test-fast: secrets

hooks:
	git config core.hooksPath .githooks

YAML_FILES := $(wildcard charts/*/Chart.yaml charts/*/values.yaml charts/*/tests/*.yaml tests/values/*/*.yaml)

lint-yaml:
	yamllint -d '{extends: relaxed, rules: {line-length: disable}}' .github/workflows renovate.json examples $(YAML_FILES)

# Lint every chart and validate what it renders. Argo CD, External Secrets and Prometheus own most of the
# kinds, and no catalog has a schema for all of them, so a missing schema is skipped.
# The test values of each chart are in tests/values/<chart>/ (HELM_VALUES_ROOT, an absolute path because the script runs
# in the chart directory). The chart agent needs the values that ai-agent gives it, and ai-agent is rendered with each example.
charts: export KUBECONFORM_IGNORE_MISSING_SCHEMAS = 1
charts: export HELM_VALUES_ROOT = $(CURDIR)/tests/values
charts:
	for chart in agent substrate-stack substrate-credential-policy substrate-idle-suspend pr-agent-webhook pr-agent-metrics model-gateway mock-mcp opencode-controller; do \
		$(CHECKS)/helm-kubeconform.sh charts/$$chart; \
	done
	for example in examples/*.yaml; do \
		helm lint charts/ai-agent --values $$example; \
		helm template charts/ai-agent --values $$example | kubeconform -strict -summary -ignore-missing-schemas; \
	done

# What the charts render, as declared tests (helm-unittest).
test-charts:
	helm unittest charts/pr-agent-metrics charts/pr-agent-webhook charts/substrate-credential-policy charts/substrate-idle-suspend charts/mock-mcp charts/opencode-controller

# What the charts hand to each other: the parent, the stack and the agents. The idle suspend script runs
# against stubs of kubectl-ate and curl (bash and jq are in the kube-devenv image).
test-scripts:
	python3 -m unittest discover -s tests
	bash charts/substrate-idle-suspend/tests/idle_suspend_test.sh
	tests/render.sh

lint-pipelines:
	$(CHECKS)/pipeline-lint.sh .

lint-renovate:
	python3 -c "import json; json.load(open('renovate.json'))"

# The entrypoint runs in the busybox sh of Alpine, so it must parse as POSIX sh.
lint-images:
	sh -n images/opencode-agent/entrypoint.sh
	shellcheck images/opencode-agent/entrypoint.sh tests/images/*.sh

# Builds one image for the platform of this host, or for PLATFORM. Nothing is pushed.
image-%:
	docker build $(if $(PLATFORM),--platform $(PLATFORM)) --tag "$*:local" images/$*

# Builds one image and runs its smoke test, tests/images/<name>.sh. The build of opencode-controller
# runs its Go unit tests, because the kube-devenv image has no Go.
test-image-%: image-%
	IMAGE="$*:local" bash tests/images/$*.sh

test-images: $(addprefix test-image-,$(IMAGES))

publish: $(addprefix publish-,$(IMAGES))

# Pushes one multi-arch image and prints its digest. CI runs it on main only.
publish-%:
	@test -n "$(REGISTRY)" || { echo "REGISTRY must be set" >&2; exit 1; }
	@test -n "$(TAG)" || { echo "TAG must be set" >&2; exit 1; }
	docker buildx build --platform linux/amd64,linux/arm64 --push --tag "$(REGISTRY)/$*:$(TAG)" --metadata-file "/tmp/publish-$*.json" images/$*
	@echo "Published $(REGISTRY)/$*:$(TAG)"
	@echo "Digest: $$(python3 -c "import json; print(json.load(open('/tmp/publish-$*.json'))['containerimage.digest'])")"

secrets:
	$(CHECKS)/secrets.sh .

commit-messages:
	$(CHECKS)/commit-messages.sh "$(BASE_REF)"
