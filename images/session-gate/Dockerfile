# The session gate: a reverse proxy in front of atenet-router that keeps an open
# browser tab from waking a suspended actor. The build stage runs go vet and the
# unit tests, so a broken gate never becomes an image. It cross-compiles on the
# platform of the builder, so the arm64 image needs no emulation.
#
# "session-gate task" is the gate of the agent type task. It serves the web UI of
# OpenCode itself, so a build stage takes the UI files out of the OpenCode binary.
# The image must be the one of images/opencode-agent (tests/test_opencode_version.py).

FROM --platform=$BUILDPLATFORM golang:1.27.4-alpine3.23@sha256:f70850ef6ce341e8b6427f677049145d63c0b7ce002d4d7e3d464828b1b96dcd AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY *.go ./
COPY extract-ui extract-ui
ARG TARGETOS TARGETARCH
RUN go vet ./... \
 && go test ./... \
 && CGO_ENABLED=0 GOOS=$TARGETOS GOARCH=$TARGETARCH go build -trimpath -ldflags=-s -o /out/session-gate .

FROM --platform=$BUILDPLATFORM ghcr.io/anomalyco/opencode:2.6.6@sha256:26b99bad81464381a53abfc5abc4e958432b6e28479a7fd8bf916099cd303263 AS opencode

FROM build AS ui
COPY --from=opencode /usr/local/bin/opencode /tmp/opencode
RUN go run ./extract-ui /tmp/opencode /ui

FROM gcr.io/distroless/static-debian13:nonroot@sha256:8ce6dd87e9823c5b48dcfb2c8604714ccb351ce59607327bcc4957448da279b5
LABEL org.opencontainers.image.source="https://github.com/bbaliyan/kube-ai-agents" \
      org.opencontainers.image.description="Keeps an open browser tab from waking a suspended Agent Substrate actor" \
      org.opencontainers.image.licenses="Apache-2.0"
COPY --from=build /out/session-gate /usr/local/bin/session-gate
COPY --from=ui /ui /usr/share/session-gate/ui
USER 65532:65532
EXPOSE 8080 8081 8082 8083
ENTRYPOINT ["session-gate"]
