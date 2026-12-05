#!/bin/sh
# Writes the OpenCode config from the environment, then starts the OpenCode
# server with its web UI. OpenCode reads a config file, not environment
# variables, for its providers and MCP servers, and the list of MCP servers
# must become a map, so a script is needed.
#
#   OPENCODE_GATEWAY_URL      Required. Base URL of the OpenAI-compatible model gateway, with /v1.
#   OPENCODE_MODEL            Required. The model name that the gateway serves.
#   OPENCODE_MCP_SERVERS      Optional. A JSON list of remote MCP servers: [{"name": ..., "url": ..., "headers": {...}}].
#   OPENCODE_SERVER_PASSWORD  Required. The password of the server. OpenCode reads it itself (user "opencode").
#   OPENCODE_GATEWAY_API_KEY  Optional. The key of the gateway, if no egress proxy adds it. OpenCode reads it itself.
set -eu

: "${OPENCODE_GATEWAY_URL:?must be set}"
: "${OPENCODE_MODEL:?must be set}"
# OPENCODE_PASSWORD is the newer name of the same setting, so either one is enough.
[ -n "${OPENCODE_SERVER_PASSWORD:-}${OPENCODE_PASSWORD:-}" ] || {
  echo "opencode-agent: OPENCODE_SERVER_PASSWORD must be set" >&2
  exit 1
}

config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
mkdir -p "$config_dir"
jq -n \
  --arg url "$OPENCODE_GATEWAY_URL" \
  --arg model "$OPENCODE_MODEL" \
  --argjson mcp "${OPENCODE_MCP_SERVERS:-[]}" '
  def server:
    if (.name | type) == "string" and (.url | type) == "string" then
      {key: .name, value: ({type: "remote", url: .url, oauth: false} + (if .headers then {headers: .headers} else {} end))}
    else error("each MCP server needs a name and a url") end;
  {
    "$schema": "https://opencode.ai/config.json",
    update: "disable",
    share: "disabled",
    model: "gateway/\($model)",
    providers: {
      gateway: {
        name: "Model gateway",
        env: ["OPENCODE_GATEWAY_API_KEY"],
        package: "@opencode/ai/providers/openai-compatible",
        settings: {baseURL: $url},
        models: {($model): {}}
      }
    },
    mcp: {servers: ($mcp | map(server) | from_entries)}
  }' >"$config_dir/opencode.json"

exec opencode serve --hostname 0.0.0.0 --port 4096 "$@"
