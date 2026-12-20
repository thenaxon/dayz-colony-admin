#!/bin/bash
# Runs before every DayZ server start as the DayZ user. Always exits 0.
set -euo pipefail

ROOT="${COLONY_ROOT:-}"
ROOT="${ROOT%/}"
CONFIG_FILE="${ROOT}/etc/dayz-colony-admin/config.env"
LIB_DIR="${ROOT}/usr/local/lib/dayz-colony-admin"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

if [[ ! -f "$LIB_DIR/patch_init.py" && -f "$SCRIPT_DIR/patch_init.py" ]]; then
  LIB_DIR="$SCRIPT_DIR"
fi

LIB_SH=""
for candidate in "$LIB_DIR/lib.sh" "$SCRIPT_DIR/lib.sh"; do
  if [[ -r "$candidate" ]]; then
    LIB_SH="$candidate"
    break
  fi
done
if [[ -z "$LIB_SH" ]]; then
  echo "Admin script: lib.sh is missing; the mission stays original."
  exit 0
fi
# shellcheck source=lib.sh
source "$LIB_SH"
if ! declare -F config_get >/dev/null 2>&1; then
  echo "Admin script: lib.sh is incomplete; the mission stays original."
  exit 0
fi

main() {
  local profiles_dir mission_dir server_cfg colony_dir init_c patch_tool mapdump_request
  profiles_dir="$(config_get "$CONFIG_FILE" PROFILES_DIR || true)"
  mission_dir="$(config_get "$CONFIG_FILE" MISSION_DIR || true)"
  server_cfg="$(config_get "$CONFIG_FILE" SERVER_CFG || true)"
  patch_tool="$LIB_DIR/patch_init.py"
  init_c="$mission_dir/init.c"

  if [[ -z "$profiles_dir" || -z "$mission_dir" ]]; then
    echo "Admin script: config.env is missing PROFILES_DIR or MISSION_DIR."
    return 0
  fi

  colony_dir="$profiles_dir/colony"
  mkdir -p "$colony_dir" || true

  # Remove any previous insertion first, so a disabled script is really gone.
  if [[ -f "$patch_tool" && -f "$init_c" ]]; then
    python3 -I "$patch_tool" remove "$init_c" >/dev/null 2>&1 || true
  fi

  if [[ -n "$server_cfg" && -r "$server_cfg" ]] && declare -F server_cfg_get >/dev/null 2>&1; then
    local template mission_name
    template="$(server_cfg_get "$server_cfg" template || true)"
    mission_name="$(basename "${mission_dir%/}")"
    if [[ -n "$template" && -n "$mission_name" && "$template" != "$mission_name" ]]; then
      echo "Mission mismatch: server template '$template' does not match MISSION_DIR '$mission_name'; set MISSION_DIR in config.env and restart the bridge and the server."
      return 0
    fi
  fi

  mapdump_request="$colony_dir/mapdump"
  if [[ -e "$mapdump_request" ]]; then
    rm -f -- "$mapdump_request"
    local dump_dir="$profiles_dir/mapdump"
    if [[ -d "$dump_dir" ]]; then
      find "$dump_dir" -maxdepth 1 -type f \
        \( -name 'meta.txt' -o -name 'places.txt' -o -name 'surfaces.txt' \
           -o -name 'done.txt' -o -name 'height_*.txt' -o -name 'surface_*.txt' \) \
        -delete 2>/dev/null || true
    fi
    rm -f -- "$colony_dir/attempt"
    if [[ -f "$patch_tool" && -f "$init_c" ]] \
      && python3 -I "$patch_tool" apply "$init_c" "$LIB_DIR/mapdump.c" MapDumpMission >/dev/null 2>&1; then
      echo "Map dump added to the mission for this start."
    else
      echo "Map dump patch failed; the mission stays original."
    fi
    return 0
  fi

  if [[ -e "$colony_dir/disabled" ]]; then
    echo "Admin script is disabled."
    return 0
  fi

  if [[ -e "$colony_dir/attempt" && ! -e "$colony_dir/started.txt" ]]; then
    date -Is > "$colony_dir/disabled" 2>/dev/null || touch "$colony_dir/disabled"
    rm -f -- "$colony_dir/attempt"
    echo "Previous start failed with the admin script; script disabled."
    return 0
  fi

  rm -f -- "$colony_dir/started.txt" "$colony_dir/state.json"
  if [[ -f "$patch_tool" && -f "$init_c" ]] \
    && python3 -I "$patch_tool" apply "$init_c" "$LIB_DIR/colony.c" ColonyMission >/dev/null 2>&1; then
    touch "$colony_dir/attempt"
    echo "Admin script added to the mission."
  else
    rm -f -- "$colony_dir/attempt"
    echo "Admin script could not be added; the mission stays original."
  fi
}

if ! main; then
  echo "Admin script setup failed; the mission stays original."
fi
exit 0
