#!/bin/bash
# Runs every minute as root. Restarts the DayZ service once if the admin
# script did not report in within START_WAIT_SECONDS.
set -euo pipefail

ROOT="${COLONY_ROOT:-}"
ROOT="${ROOT%/}"
CONFIG_FILE="${ROOT}/etc/dayz-colony-admin/config.env"
LIB_DIR="${ROOT}/usr/local/lib/dayz-colony-admin"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

LIB_SH=""
for candidate in "$LIB_DIR/lib.sh" "$SCRIPT_DIR/lib.sh"; do
  if [[ -r "$candidate" ]]; then
    LIB_SH="$candidate"
    break
  fi
done
if [[ -z "$LIB_SH" ]]; then
  exit 0
fi
# shellcheck source=lib.sh
source "$LIB_SH"
if ! declare -F config_get >/dev/null 2>&1; then
  exit 0
fi


service="$(config_get "$CONFIG_FILE" DAYZ_SERVICE || true)"
profiles_dir="$(config_get "$CONFIG_FILE" PROFILES_DIR || true)"
wait_seconds="$(config_get "$CONFIG_FILE" START_WAIT_SECONDS || true)"
wait_seconds="${wait_seconds:-360}"

if [[ -z "$service" || -z "$profiles_dir" ]]; then
  exit 0
fi
if [[ "$service" != *.service ]]; then
  service="${service}.service"
fi
if ! [[ "$wait_seconds" =~ ^[0-9]+$ ]]; then
  wait_seconds=360
fi

colony_dir="$profiles_dir/colony"
attempt="$colony_dir/attempt"

if [[ ! -e "$attempt" || -e "$colony_dir/started.txt" || -e "$colony_dir/disabled" ]]; then
  exit 0
fi

state="$(systemctl show -p SubState --value "$service" 2>/dev/null || true)"
if [[ "$state" != "running" && "$state" != "active" ]]; then
  state="$(systemctl show -p ActiveState --value "$service" 2>/dev/null || true)"
fi
if [[ "$state" != "running" && "$state" != "active" ]]; then
  state="$(systemctl is-active "$service" 2>/dev/null || true)"
fi
if [[ "$state" != "running" && "$state" != "active" ]]; then
  exit 0
fi

now="$(date +%s)"
mtime="$(stat -c %Y "$attempt" 2>/dev/null || echo "$now")"
age=$((now - mtime))
if (( age < wait_seconds )); then
  exit 0
fi

echo "<4>DayZ admin script has not reported after ${age}s; restarting ${service} once."
systemctl restart --no-block "$service" || systemctl restart "$service" || true
exit 0
