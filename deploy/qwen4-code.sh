#!/usr/bin/env bash
# Qwen Code daemon for the web UI's Code mode (systemd unit qwen4-code, or launchd local.qwen4.code).
# Loopback only, bearer token required. Projects come from $QWEN_HOME/projects.json; Settings → Code in
# the web UI edits that file and restarts this service.
#
# Overrides (environment): QWEN_HOME (default ~/.config/qwen-code), QWEN4_CONFIG_DIR (~/.config/qwen4),
# QWEN_BIN (the qwen executable; default: ~/.local/share/qwen-code/node_modules/.bin/qwen, else qwen on PATH),
# QWEN_CODE_PORT (4170).
set -euo pipefail
export QWEN_HOME=${QWEN_HOME:-$HOME/.config/qwen-code}
cfg=${QWEN4_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/qwen4}
QWEN4_API_KEY=$(head -n1 "$cfg/api-key"); export QWEN4_API_KEY
QWEN_SERVER_TOKEN=$(head -n1 "$QWEN_HOME/server-token"); export QWEN_SERVER_TOKEN
# GitHub plugin: a token you create yourself (fine-grained, only the repos you want), one line in this file
if [[ -f $QWEN_HOME/github-token ]]; then
  GITHUB_PERSONAL_ACCESS_TOKEN=$(head -n1 "$QWEN_HOME/github-token"); export GITHUB_PERSONAL_ACCESS_TOKEN
fi
bin=${QWEN_BIN:-$HOME/.local/share/qwen-code/node_modules/.bin/qwen}
[[ -x $bin ]] || bin=$(command -v qwen) || { echo "qwen not found: install Qwen Code or set QWEN_BIN" >&2; exit 1; }

mkdir -p "$HOME/Qwen Code"
mapfile -t projects < <(python3 -I -c '
import json, os
home = os.environ["QWEN_HOME"]
try:
    ps = json.load(open(os.path.join(home, "projects.json")))
except Exception:
    ps = []
ps = [os.path.expanduser(p) for p in ps if isinstance(p, str) and os.path.isdir(os.path.expanduser(p))]
print("\n".join(ps or [os.path.expanduser("~/Qwen Code")]))
')
args=()
for p in "${projects[@]}"; do args+=(--workspace "$p"); done
cd "${projects[0]}"
exec "$bin" serve --port "${QWEN_CODE_PORT:-4170}" --no-web --require-auth "${args[@]}"
