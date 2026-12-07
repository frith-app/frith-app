#!/usr/bin/env bash
# Frith one-click bootstrap installer for macOS and Linux.
#
# Usage (one-line install, no sudo, no Homebrew, no Xcode required):
#   curl -fsSL https://raw.githubusercontent.com/frith-app/frith-app/main/install.sh | bash
#
# Flags:
#   --bootstrap-only   Install uv/Python/repo/venv and the `frith` command, then exit (used by Frith Desktop)
#   --no-open          Start the Setup Wizard without auto-opening a browser
#   --listen <addr>    Bind address for the Setup Wizard (e.g. 0.0.0.0 on a headless server)
#   --port <num>       Port for the Setup Wizard (default 8099)
#   --app-dir <path>   Install directory (default ~/.local/share/frith-app)
set -euo pipefail

REPO_OWNER="${FRITH_REPO_OWNER:-frith-app}"
REPO_NAME="${FRITH_REPO_NAME:-frith-app}"
REPO_BRANCH="${FRITH_REPO_BRANCH:-main}"
APP_DIR="${FRITH_APP_DIR:-$HOME/.local/share/frith-app}"
LOCAL_BIN="$HOME/.local/bin"

BOOTSTRAP_ONLY=0
NO_OPEN=0
LISTEN="127.0.0.1"
PORT="8099"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --bootstrap-only) BOOTSTRAP_ONLY=1; shift ;;
    --no-open)        NO_OPEN=1; shift ;;
    --listen)         LISTEN="${2:?missing value for --listen}"; shift 2 ;;
    --port)           PORT="${2:?missing value for --port}"; shift 2 ;;
    --app-dir)        APP_DIR="${2:?missing value for --app-dir}"; shift 2 ;;
    -h|--help)
      sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

say()  { printf '\n\033[1m==>\033[0m %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
fail() { printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }

export PATH="$LOCAL_BIN:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p "$LOCAL_BIN"

# 1. Detect if we're already running from inside a local checkout of Frith
SCRIPT_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
USE_SCRIPT_DIR=0
if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/server.py" && -f "$SCRIPT_DIR/setup_server.py" ]]; then
  APP_DIR="$SCRIPT_DIR"
  USE_SCRIPT_DIR=1
fi
APP_DIR="${APP_DIR%/}"

# 1a. Serialize concurrent bootstraps of the same install dir. Frith Desktop starts one in the
#     background while the Setup Wizard is already open; the wizard's "Prepare Frith runtime" step
#     may start another. macOS has no `flock`, so take an atomic `mkdir` lock that records our PID.
#     A lock whose PID is gone (or that never got a PID within 15 s) is stale and is removed.
#     setup_apply.py reads the same files (keep the naming in sync with bootstrap_lock_paths()):
#       <parent>/.<name>.bootstrap.lock/pid   present while a bootstrap runs
#       <parent>/.<name>.bootstrap.status     "running <pid>" | "ok" | "fail <exit code>"
mkdir -p "$(dirname "$APP_DIR")"
LOCK_BASE="$(dirname "$APP_DIR")/.$(basename "$APP_DIR").bootstrap"
LOCK_DIR="$LOCK_BASE.lock"
STATUS_FILE="$LOCK_BASE.status"
LOCK_HELD=0
TMP_DIR=""

lock_is_stale() {
  local pid=""
  [[ -f "$LOCK_DIR/pid" ]] && pid="$(cat "$LOCK_DIR/pid" 2>/dev/null || true)"
  if [[ -n "$pid" ]]; then
    if kill -0 "$pid" 2>/dev/null; then return 1; fi
    return 0
  fi
  local now mtime
  now="$(date +%s)"
  mtime="$(stat -f %m "$LOCK_DIR" 2>/dev/null || stat -c %Y "$LOCK_DIR" 2>/dev/null || echo "$now")"
  (( now - mtime > 15 ))
}

release_bootstrap_lock() {
  if [[ "$LOCK_HELD" == "1" ]]; then
    rm -rf "$LOCK_DIR"
    LOCK_HELD=0
  fi
}

on_exit() {
  local code=$?
  [[ -n "$TMP_DIR" ]] && rm -rf "$TMP_DIR"
  if [[ "$LOCK_HELD" == "1" ]]; then
    if [[ "$code" != "0" ]]; then
      printf 'fail %s\n' "$code" > "$STATUS_FILE" 2>/dev/null || true
    fi
    release_bootstrap_lock
  fi
}
trap on_exit EXIT

WAITED_FOR_OTHER=0
while ! mkdir "$LOCK_DIR" 2>/dev/null; do
  if lock_is_stale; then
    rm -rf "$LOCK_DIR"
    continue
  fi
  if [[ "$WAITED_FOR_OTHER" == "0" ]]; then
    say "Waiting for another Frith setup step that is preparing $APP_DIR"
    WAITED_FOR_OTHER=1
  fi
  sleep 0.5
done
echo "$$" > "$LOCK_DIR/pid"
LOCK_HELD=1
PREV_STATUS="$(cat "$STATUS_FILE" 2>/dev/null || true)"
printf 'running %s\n' "$$" > "$STATUS_FILE"

if [[ "$WAITED_FOR_OTHER" == "1" && "$BOOTSTRAP_ONLY" == "1" && "$PREV_STATUS" == "ok" && -x "$APP_DIR/venv/bin/python" ]]; then
  echo "ok" > "$STATUS_FILE"
  release_bootstrap_lock
  note "Frith runtime was already prepared at $APP_DIR"
  exit 0
fi

if [[ "$USE_SCRIPT_DIR" == "1" ]]; then
  say "Using Frith folder at $APP_DIR"
else
  say "Downloading Frith into $APP_DIR"
  # Avoid triggering macOS's Xcode Command Line Tools dialog on bare `git` stubs
  HAS_REAL_GIT=0
  if command -v git >/dev/null 2>&1; then
    if [[ "$(uname -s)" != "Darwin" ]] || xcode-select -p >/dev/null 2>&1; then
      HAS_REAL_GIT=1
    fi
  fi

  if [[ -d "$APP_DIR/.git" && "$HAS_REAL_GIT" == "1" ]]; then
    note "Updating existing Frith install..."
    git -C "$APP_DIR" pull --ff-only || note "Could not fast-forward; continuing with local copy."
  elif [[ "$HAS_REAL_GIT" == "1" && ! -d "$APP_DIR" ]]; then
    git clone --depth 1 --branch "$REPO_BRANCH" "https://github.com/${REPO_OWNER}/${REPO_NAME}.git" "$APP_DIR"
  elif [[ ! -f "$APP_DIR/server.py" ]]; then
    command -v curl >/dev/null 2>&1 || fail "curl is required to download Frith."
    command -v tar >/dev/null 2>&1 || fail "tar is required to unpack Frith."
    TMP_DIR="$(mktemp -d)"
    TAR_URL="https://github.com/${REPO_OWNER}/${REPO_NAME}/archive/${REPO_BRANCH}.tar.gz"   # a branch or a tag
    note "Fetching $TAR_URL"
    curl -fsSL "$TAR_URL" -o "$TMP_DIR/frith.tar.gz" || fail "Could not download Frith from GitHub."
    tar -xzf "$TMP_DIR/frith.tar.gz" -C "$TMP_DIR"
    EXTRACTED="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
    [[ -n "$EXTRACTED" && -f "$EXTRACTED/server.py" ]] || fail "Downloaded archive did not contain Frith."
    mkdir -p "$APP_DIR"
    cp -R "$EXTRACTED"/. "$APP_DIR"/
    rm -rf "$TMP_DIR"
    TMP_DIR=""
  fi
fi

# 2. Ensure uv (standalone Python manager, no sudo) or Python 3.11+
UV_BIN="$(command -v uv || true)"
if [[ -z "$UV_BIN" && -x "$LOCAL_BIN/uv" ]]; then
  UV_BIN="$LOCAL_BIN/uv"
fi

if [[ -z "$UV_BIN" ]] && command -v curl >/dev/null 2>&1; then
  say "Installing uv (fast Python runtime manager, no sudo)"
  if curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$LOCAL_BIN" UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1; then
    if [[ -x "$LOCAL_BIN/uv" ]]; then
      UV_BIN="$LOCAL_BIN/uv"
    fi
  else
    note "Could not install uv; falling back to system Python 3.11+."
  fi
fi

# 3. Create venv & install Python dependencies
VENV_DIR="$APP_DIR/venv"
VENV_PY="$VENV_DIR/bin/python"

say "Setting up Frith's private Python environment"
if [[ -n "$UV_BIN" ]]; then
  if [[ ! -x "$VENV_PY" ]]; then
    "$UV_BIN" venv --python 3.12 "$VENV_DIR"
  fi
  "$UV_BIN" pip install --python "$VENV_PY" -r "$APP_DIR/requirements.txt"
else
  SYS_PY=""
  for cand in python3.12 python3.11 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        SYS_PY="$(command -v "$cand")"
        break
      fi
    fi
  done
  [[ -n "$SYS_PY" ]] || fail "Python 3.11+ was not found and uv could not be installed. Install Python 3.12 from python.org and re-run."
  if [[ ! -x "$VENV_PY" ]]; then
    "$SYS_PY" -m venv "$VENV_DIR"
  fi
  "$VENV_PY" -m pip install --upgrade pip >/dev/null 2>&1 || true
  "$VENV_PY" -m pip install -r "$APP_DIR/requirements.txt"
fi

# 4. Install the friendly `frith` command into ~/.local/bin
say "Installing the 'frith' command in $LOCAL_BIN/frith"
cat > "$LOCAL_BIN/frith" <<EOF
#!/usr/bin/env bash
exec "$VENV_PY" -I "$APP_DIR/frithctl.py" "\$@"
EOF
chmod +x "$LOCAL_BIN/frith"

# Ensure ~/.local/bin is in user's shell profile if not already present
for rc in "$HOME/.zshrc" "$HOME/.bashrc"; do
  if [[ -f "$rc" ]] && ! grep -q '\.local/bin' "$rc" 2>/dev/null; then
    printf '\n# Frith CLI\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$rc"
  fi
done

echo "ok" > "$STATUS_FILE"
release_bootstrap_lock

if [[ "$BOOTSTRAP_ONLY" == "1" ]]; then
  note "Frith runtime ready at $APP_DIR"
  exit 0
fi

# 5. Launch the interactive web Setup Wizard
say "Opening the Frith Setup Wizard"
WIZARD_ARGS=("--listen" "$LISTEN" "--port" "$PORT")
if [[ "$NO_OPEN" == "0" && "$LISTEN" == "127.0.0.1" ]]; then
  WIZARD_ARGS+=("--open")
fi
exec "$VENV_PY" -I "$APP_DIR/setup_server.py" "${WIZARD_ARGS[@]}"
