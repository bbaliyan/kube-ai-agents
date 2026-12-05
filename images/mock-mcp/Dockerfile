# A mock MCP server for tests: the upstream reference server
# @modelcontextprotocol/server-everything over Streamable HTTP on port 3001, at
# the path /mcp. It stands in for real MCP servers, so a test needs no system
# behind them.
#
# The version is in package.json and the lock file holds the whole tree, so
# Renovate updates them together.

FROM node:24.23.0-alpine3.25@sha256:c20202e30389495313c0525dea9595a486ff2b09dda6bdf40bf95706e2498a54
LABEL org.opencontainers.image.source="https://github.com/bbaliyan/kube-ai-agents" \
      org.opencontainers.image.description="MCP reference server server-everything over Streamable HTTP" \
      org.opencontainers.image.licenses="Apache-2.0"

WORKDIR /opt/mock-mcp
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts && npm cache clean --force

# The user node of the base image, as a number, so runAsNonRoot can verify it.
USER 1000:1000
# The server listens on loopback unless HOST is set, and a pod port cannot reach loopback.
ENV HOST=0.0.0.0 PORT=3001
EXPOSE 3001
# Node as PID 1 ignores SIGTERM. The server closes cleanly on SIGINT.
STOPSIGNAL SIGINT
ENTRYPOINT ["node", "node_modules/@modelcontextprotocol/server-everything/dist/index.js", "streamableHttp"]
