#!/bin/bash
# Uninstall dayz-colony-admin. Does not restart the DayZ server.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${COLONY_ROOT:-}"
ROOT="${ROOT%/}"
CONFIG_DIR="${ROOT}/etc/dayz-colony-admin"
CONFIG_FILE="${CONFIG_DIR}/config.env"
LIB_DIR="${ROOT}/usr/local/lib/dayz-colony-admin"
BIN_DIR="${ROOT}/usr/local/bin"
STATE_DIR="${ROOT}/var/lib/dayz-colony-admin"
UNIT_DIR="${ROOT}/etc/systemd/system"
if [[ -r "$SCRIPT_DIR/lib.sh" ]]; then
  # shellcheck source=lib.sh
  source "$SCRIPT_DIR/lib.sh"
elif [[ -r "$LIB_DIR/lib.sh" ]]; then
  # shellcheck source=lib.sh
  source "$LIB_DIR/lib.sh"
else
  echo "Error: lib.sh is missing" >&2
  exit 1
fi

ASSUME_YES=0
PURGE=0

die() {
  echo "Error: $*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: uninstall.sh [--yes] [--purge]
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes) ASSUME_YES=1 ;;
    --purge) PURGE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown option: $1" ;;
  esac
  shift
done

if [[ "$(id -u)" -ne 0 ]]; then
  die "uninstall.sh must be run as root"
fi


mission_dir="$(config_get "$CONFIG_FILE" MISSION_DIR || true)"
dayz_service="$(config_get "$CONFIG_FILE" DAYZ_SERVICE || true)"
if [[ -n "$dayz_service" && "$dayz_service" != *.service ]]; then
  service_unit="${dayz_service}.service"
else
  service_unit="$dayz_service"
fi

if [[ "$ASSUME_YES" -ne 1 ]]; then
  answer=""
  read -r -p "Remove dayz-colony-admin? [y/N] " answer || true
  if ! [[ "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]; then
    echo "Cancelled."
    exit 0
  fi
  if [[ "$PURGE" -eq 1 ]]; then
    answer=""
    read -r -p "Also delete configuration, logbook, movements, maps and the mission backup? [y/N] " answer || true
    if [[ "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]; then
      PURGE=1
    else
      PURGE=0
    fi
  fi
fi

patch_tool="$LIB_DIR/patch_init.py"
if [[ ! -f "$patch_tool" && -f "$SCRIPT_DIR/../tools/patch_init.py" ]]; then
  patch_tool="$SCRIPT_DIR/../tools/patch_init.py"
fi
if [[ -n "$mission_dir" && -f "$mission_dir/init.c" && -f "$patch_tool" ]]; then
  python3 -I "$patch_tool" remove "$mission_dir/init.c" || die "could not remove the admin script from $mission_dir/init.c"
fi

systemctl disable --now dayz-colony-admin-bridge.service 2>/dev/null || true
systemctl disable --now dayz-colony-admin-web.service 2>/dev/null || true
systemctl disable --now dayz-colony-admin-watchdog.timer 2>/dev/null || true

rm -f -- \
  "$UNIT_DIR/dayz-colony-admin-bridge.service" \
  "$UNIT_DIR/dayz-colony-admin-watchdog.service" \
  "$UNIT_DIR/dayz-colony-admin-watchdog.timer" \
  "$UNIT_DIR/dayz-colony-admin-web.service"
if [[ -n "$service_unit" ]]; then
  dropin_dir="${UNIT_DIR}/${service_unit}.d"
  rm -f -- "${dropin_dir}/50-colony-admin.conf"
  rmdir "$dropin_dir" 2>/dev/null || true
fi
systemctl daemon-reload 2>/dev/null || true

if [[ "$LIB_DIR" == */dayz-colony-admin ]]; then
  rm -rf -- "$LIB_DIR"
fi
rm -f -- "$BIN_DIR/colony-admin"

if [[ "$PURGE" -eq 1 ]]; then
  rm -rf -- "$CONFIG_DIR" "$STATE_DIR"
  echo "Removed configuration and state data."
else
  echo "Kept $CONFIG_DIR and $STATE_DIR (use --purge to remove them)."
fi

echo "The admin script was removed from init.c; the DayZ server is not restarted."
echo "Restart the DayZ server to make the removal active."
echo "The adminLogPlacement and adminLogBuildActions lines were left in the server config."
