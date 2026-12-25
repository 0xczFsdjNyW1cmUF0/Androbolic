#!/usr/bin/env bash
# Run only on a fresh hosted runner, never against a developer's server.
set -euo pipefail
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
[[ "$(git rev-parse HEAD)" == "${EXPECTED_SHA:?Expected commit is required}" ]]
unset ADB_SERVER_SOCKET ANDROID_ADB_SERVER_ADDRESS ANDROID_ADB_SERVER_PORT ANDROID_SERIAL

python3 -B start.py setup-adb --source open
open_client=$(python3 -B - <<'PY'
import platform
from androbolic import adb_tools, open_adb, start
cache = adb_tools.cache_dir()
host = platform.system()
binary = open_adb.cached(cache, host)
assert binary and binary == start.ensure_adb(cache) == adb_tools.find_adb(cache, host)
print(binary.resolve())
PY
)
export PATH="$(dirname "$open_client"):$PATH"
[[ "$(command -v adb)" == "$open_client" ]]
adb version | grep '^Version .*android-tools-static'
if lsof -nP -t -iTCP:5037 -sTCP:LISTEN >/dev/null; then adb kill-server; fi
adb start-server

# Check the actual listener. PATH alone doesn't identify the ADB server.
open_listener() {
  local pid
  pid=$(lsof -nP -t -iTCP:5037 -sTCP:LISTEN | sort -u)
  [[ "$pid" =~ ^[0-9]+$ ]]
  if [[ "$RUNNER_OS" == Linux ]]; then
    [[ "/proc/$pid/exe" -ef "$open_client" ]]
  else
    adb server-status | grep -F "$open_client" >/dev/null
  fi
  open_pid=$pid
}

verify_open_server() {
  local original=$open_pid
  [[ "$(command -v adb)" == "$open_client" ]]
  open_listener
  [[ "$open_pid" == "$original" ]]
  adb host-features >/dev/null
  echo "PASS same verified open ADB client and server ($RUNNER_OS, $(uname -m))."
}

open_listener
adb devices >/dev/null
python3 -B start.py setup-adb
verify_open_server
