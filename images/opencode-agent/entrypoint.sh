#!/bin/sh
# Writes the OpenCode config from the environment, then starts the OpenCode
# server with its web UI. OpenCode reads a config file, not environment
# variables, for its providers and MCP servers, and the list of MCP servers
# must become a map, so a script is needed. The variables are in the README,
# section Images.
set -eu

: "${OPENCODE_GATEWAY_URL:?must be set}"
: "${OPENCODE_MODEL:?must be set}"
port="${OPENCODE_PORT:-4096}"
# OPENCODE_PASSWORD is the newer name of the same setting, so either one is enough.
[ -n "${OPENCODE_SERVER_PASSWORD:-}${OPENCODE_PASSWORD:-}" ] || {
  echo "opencode-agent: OPENCODE_SERVER_PASSWORD must be set" >&2
  exit 1
}

# The headers of an MCP server can hold a token, so only this user reads the config.
umask 077
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
mkdir -p "$config_dir"
jq -n \
  --arg url "$OPENCODE_GATEWAY_URL" \
  --arg model "$OPENCODE_MODEL" \
  --argjson models "${OPENCODE_MODELS:-[]}" \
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
    # The last matching policy wins, so only the gateway stays. OpenCode also ships a public provider.
    experimental: {
      policies: [
        {action: "provider.use", resource: "*", effect: "deny"},
        {action: "provider.use", resource: "gateway", effect: "allow"}
      ]
    },
    providers: {
      gateway: {
        name: "Model gateway",
        env: ["OPENCODE_GATEWAY_API_KEY"],
        package: "@opencode/ai/providers/openai-compatible",
        settings: {baseURL: $url},
        models: (if ($models | type) == "array" then [$model] + $models | map({key: ., value: {}}) | from_entries
                 else error("OPENCODE_MODELS must be a JSON list") end)
      }
    },
    mcp: {servers: (if ($mcp | type) == "array" then $mcp | map(server) | from_entries
                    else error("OPENCODE_MCP_SERVERS must be a JSON list") end)}
  }' >"$config_dir/opencode.json"

exec opencode serve --hostname 0.0.0.0 --port "$port" "$@"
