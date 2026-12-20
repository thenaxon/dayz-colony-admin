#!/bin/bash
# Install or update dayz-colony-admin. Must be run as root from the checkout.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname -- "$SCRIPT_DIR")"
# shellcheck source=lib.sh
source "$SCRIPT_DIR/lib.sh"
ROOT="${COLONY_ROOT:-}"
ROOT="${ROOT%/}"
CONFIG_DIR="${ROOT}/etc/dayz-colony-admin"
CONFIG_FILE="${CONFIG_DIR}/config.env"
LIB_DIR="${ROOT}/usr/local/lib/dayz-colony-admin"
BIN_DIR="${ROOT}/usr/local/bin"
STATE_DIR="${ROOT}/var/lib/dayz-colony-admin"
UNIT_DIR="${ROOT}/etc/systemd/system"
MAP_DIR_DEFAULT="${STATE_DIR}/map"
HISTORY_DB_DEFAULT="${STATE_DIR}/history.db"
LOG_FILE_DEFAULT="${STATE_DIR}/admin.log"
BACKUP_FILE="${STATE_DIR}/backup/mission-before-install.tar.gz"

SERVICE_OPT=""
ASSUME_YES=0
WITH_WEB=0
WEB_PORT_OPT=""
WEB_HOST_OPT=""
BRIDGE_HOST_OPT=""
CONFIG_PROVIDED=""
DRY_RUN=0
GENERATED_WEB_PASSWORD=""
WEB_WAS_INSTALLED=0
if [[ -f "$UNIT_DIR/dayz-colony-admin-web.service" || -d "$LIB_DIR/web" || -f "$CONFIG_DIR/web-secrets.env" ]]; then
  WEB_WAS_INSTALLED=1
fi

CONFIG_KEYS=(
  DAYZ_SERVICE DAYZ_USER SERVER_DIR SERVER_CFG START_WAIT_SECONDS
  BRIDGE_HOST BRIDGE_PORT BRIDGE_TOKEN_FILE PROFILES_DIR MISSION_DIR MAP_DIR
  HISTORY_DB LOG_FILE TIMEZONE TRACK_DAYS MAX_PLAYERS RCON_HOST RCON_PORT
  RCON_PASSWORD_FILE WEB_HOST WEB_PORT BRIDGE_URL SERVER_NAME DEFAULT_LANG
  COOKIE_SECURE
)

die() {
  echo "Error: $*" >&2
  exit 1
}

warn() {
  echo "Warning: $*" >&2
}

usage() {
  cat <<'EOF'
Usage: install.sh [options]

Options:
  --service NAME    DayZ systemd service name
  --yes             do not ask questions
  --with-web        install the optional web interface
  --web-port N      web HTTP port (default 8795)
  --web-host ADDR   web bind address
  --bridge-host ADDR bridge bind address
  --config FILE     take values from this config.env
  --dry-run         print what would happen and change nothing
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --service)
      shift
      [[ $# -gt 0 ]] || die "--service needs a value"
      SERVICE_OPT="$1"
      ;;
    --yes)
      ASSUME_YES=1
      ;;
    --with-web)
      WITH_WEB=1
      ;;
    --web-port)
      shift
      [[ $# -gt 0 ]] || die "--web-port needs a value"
      WEB_PORT_OPT="$1"
      ;;
    --web-host)
      shift
      [[ $# -gt 0 ]] || die "--web-host needs a value"
      WEB_HOST_OPT="$1"
      ;;
    --bridge-host)
      shift
      [[ $# -gt 0 ]] || die "--bridge-host needs a value"
      BRIDGE_HOST_OPT="$1"
      ;;
    --config)
      shift
      [[ $# -gt 0 ]] || die "--config needs a file"
      CONFIG_PROVIDED="$1"
      ;;
    --dry-run)
      DRY_RUN=1
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage >&2
      die "unknown option: $1"
      ;;
  esac
  shift
done

if [[ -n "$WEB_PORT_OPT" ]] && ! [[ "$WEB_PORT_OPT" =~ ^[0-9]+$ && "$WEB_PORT_OPT" -ge 1 && "$WEB_PORT_OPT" -le 65535 ]]; then
  die "--web-port must be a number between 1 and 65535"
fi
if [[ -n "$WEB_HOST_OPT" && "$WEB_HOST_OPT" == *$'\n'* ]]; then
  die "--web-host contains an invalid newline"
fi
if [[ -n "$BRIDGE_HOST_OPT" && "$BRIDGE_HOST_OPT" == *$'\n'* ]]; then
  die "--bridge-host contains an invalid newline"
fi

if [[ "$(id -u)" -ne 0 ]]; then
  die "install.sh must be run as root"
fi
command -v systemctl >/dev/null 2>&1 || die "systemd is required (systemctl not found)"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
PYTHON_BIN="$(command -v python3)"
if ! python3 -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  die "python3 >= 3.10 is required"
fi

[[ -f "$PROJECT_ROOT/bridge/bridge.py" ]] || die "bridge/bridge.py is missing; run install.sh from the checkout"
[[ -f "$PROJECT_ROOT/script/colony.c" ]] || die "script/colony.c is missing"
[[ -f "$PROJECT_ROOT/tools/patch_init.py" ]] || die "tools/patch_init.py is missing"
[[ -f "$PROJECT_ROOT/tools/render_map.py" ]] || die "tools/render_map.py is missing"

declare -A EXISTING_CFG=()
declare -A PROVIDED_CFG=()
declare -A VALS=()

load_config_file() {
  local file="$1" target="$2"
  local line k trimmed
  # shellcheck disable=SC2034
  local -n map_ref="$target"
  [[ -r "$file" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    trimmed="${line#"${line%%[![:space:]]*}"}"
    [[ -z "$trimmed" ]] && continue
    [[ "${trimmed:0:1}" == "#" || "${trimmed:0:1}" == ";" ]] && continue
    [[ "$line" == *=* ]] || continue
    k="${line%%=*}"
    k="${k#"${k%%[![:space:]]*}"}"
    k="${k%"${k##*[![:space:]]}"}"
    [[ -n "$k" ]] || continue
    # shellcheck disable=SC2034
    map_ref["$k"]="$(config_get "$file" "$k")"
  done < "$file"
}

if [[ -f "$CONFIG_FILE" ]]; then
  load_config_file "$CONFIG_FILE" EXISTING_CFG
fi
if [[ -n "$CONFIG_PROVIDED" ]]; then
  [[ -f "$CONFIG_PROVIDED" ]] || die "config file not found: $CONFIG_PROVIDED"
  load_config_file "$CONFIG_PROVIDED" PROVIDED_CFG
fi

get_assigned() {
  local key="$1"
  if [[ -n "${EXISTING_CFG[$key]+x}" ]]; then
    GOT_VALUE="${EXISTING_CFG[$key]}"
    return 0
  fi
  if [[ -n "${PROVIDED_CFG[$key]+x}" ]]; then
    GOT_VALUE="${PROVIDED_CFG[$key]}"
    return 0
  fi
  GOT_VALUE=""
  return 1
}

pref_nonempty() {
  local key="$1" value=""
  if get_assigned "$key"; then
    value="$GOT_VALUE"
  fi
  printf '%s' "$value"
}

ask_value() {
  local key="$1" prompt="$2" value=""
  if [[ "$ASSUME_YES" -eq 1 ]]; then
    die "missing required value: $key"
  fi
  while [[ -z "$value" ]]; do
    read -r -p "$prompt ($key): " value || die "missing required value: $key"
  done
  printf '%s' "$value"
}

extract_unit_field() {
  local text="$1" field="$2"
  printf '%s\n' "$text" | awk -v f="$field" '
    BEGIN { target=tolower(f) }
    {
      line=$0
      sub(/\r$/, "", line)
      low=tolower(line)
      if (low ~ "^[[:space:]]*" target "[[:space:]]*=") {
        sub(/^[^=]*=/, "", line)
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", line)
        print line
        exit
      }
    }'
}

extract_execstart() {
  local text="$1"
  printf '%s\n' "$text" | awk '
    BEGIN { capture=0; hold="" }
    {
      line=$0
      sub(/\r$/, "", line)
      if (!capture) {
        low=tolower(line)
        if (low ~ /^[[:space:]]*execstart[[:space:]]*=/) {
          sub(/^[^=]*=/, "", line)
          capture=1
        } else {
          next
        }
      }
      if (line ~ /\\[ \t]*$/) {
        sub(/\\[ \t]*$/, "", line)
        hold = hold line " "
        next
      }
      print hold line
      exit
    }
    END { if (capture && hold != "") print hold }
  '
}

join_continuations() {
  local text="$1"
  printf '%s\n' "$text" | awk '
    BEGIN { hold="" }
    {
      line=$0
      sub(/\r$/, "", line)
      if (line ~ /\\[ \t]*$/) {
        sub(/\\[ \t]*$/, "", line)
        hold = hold line " "
        next
      }
      print hold line
      hold=""
    }
    END { if (hold != "") print hold }
  '
}

get_unit_text() {
  local unit="$1" text="" file=""
  text="$(systemctl cat "$unit" 2>/dev/null || true)"
  if [[ -z "$text" ]]; then
    file="$(systemctl show -p FragmentPath --value "$unit" 2>/dev/null || true)"
    if [[ -n "$file" && -f "$file" ]]; then
      text="$(cat "$file")"
    fi
  fi
  if [[ -z "$text" && -f "$UNIT_DIR/$unit" ]]; then
    text="$(cat "$UNIT_DIR/$unit")"
  fi
  if [[ -z "$text" ]]; then
    text="$(systemctl show -p ExecStart --value "$unit" 2>/dev/null || true)"
  fi
  printf '%s' "$text"
}

resolve_path() {
  local base="$1" path="$2"
  if [[ "$path" != /* ]]; then
    path="${base%/}/${path#./}"
  fi
  python3 -I -c 'import os,sys; print(os.path.normpath(sys.argv[1]))' "$path"
}

extract_flag_value() {
  local text="$1" flag="$2" re val
  re="-${flag}=\"([^\"]+)\""
  if [[ "$text" =~ $re ]]; then
    printf '%s' "${BASH_REMATCH[1]}"
    return 0
  fi
  re="-${flag}='([^']+)'"
  if [[ "$text" =~ $re ]]; then
    printf '%s' "${BASH_REMATCH[1]}"
    return 0
  fi
  re="-${flag}=([^[:space:]]+)"
  if [[ "$text" =~ $re ]]; then
    val="${BASH_REMATCH[1]}"
    val="${val%\"}"
    val="${val#\"}"
    val="${val%\'}"
    val="${val#\'}"
    printf '%s' "$val"
    return 0
  fi
  return 1
}

collect_candidate_units() {
  local out="" line word unit
  local -a listed=()
  local -A seen=()
  out="$(systemctl list-units --type=service --all --no-legend --plain 2>/dev/null || true)"
  if [[ -z "$out" ]]; then
    out="$(systemctl list-unit-files --type=service --no-legend --plain 2>/dev/null || true)"
  fi
  while IFS= read -r line; do
    [[ -z "$line" ]] && continue
    for word in $line; do
      if [[ "$word" =~ ^[A-Za-z0-9_.@-]+\.service$ ]]; then
        listed+=("$word")
        break
      fi
    done
  done <<< "$out"
  if [[ -d "$UNIT_DIR" ]]; then
    shopt -s nullglob
    for unit in "$UNIT_DIR"/*.service; do
      listed+=("$(basename "$unit")")
    done
    shopt -u nullglob
  fi
  CANDIDATE_UNITS=()
  for unit in "${listed[@]}"; do
    [[ "$unit" == dayz-colony-admin-*.service ]] && continue
    if [[ -z "${seen[$unit]+x}" ]]; then
      seen["$unit"]=1
      CANDIDATE_UNITS+=("$unit")
    fi
  done
}

inspect_unit() {
  local unit="$1" text exec_raw exec_line work candidate resolved content idx max first_hex
  INSPECT_USER=""
  INSPECT_WORKDIR=""
  INSPECT_ARGS_TEXT=""
  INSPECT_IS_DAYZ=0
  text="$(get_unit_text "$unit")"
  [[ -n "$text" ]] || return 1
  INSPECT_USER="$(extract_unit_field "$text" User)"
  INSPECT_WORKDIR="$(extract_unit_field "$text" WorkingDirectory)"
  exec_raw="$(extract_execstart "$text")"
  exec_raw="${exec_raw%$'\r'}"
  exec_line="${exec_raw#"${exec_raw%%[![:space:]]*}"}"
  while [[ "$exec_line" == [-@+!:]* ]]; do
    exec_line="${exec_line:1}"
  done
  [[ -n "$exec_line" ]] || return 1
  INSPECT_ARGS_TEXT="$exec_line"
  if [[ "$exec_line" == *DayZServer* ]]; then
    INSPECT_IS_DAYZ=1
    return 0
  fi

  work="$INSPECT_WORKDIR"
  [[ -n "$work" ]] || work="$ROOT"
  local -a tokens=()
  read -r -a tokens <<< "$exec_line"
  idx=0
  max=${#tokens[@]}
  while (( idx < max && idx < 4 )); do
    candidate="${tokens[$idx]}"
    candidate="${candidate%\"}"
    candidate="${candidate#\"}"
    candidate="${candidate%\'}"
    candidate="${candidate#\'}"
    idx=$((idx + 1))
    [[ -n "$candidate" ]] || continue
    if [[ "$candidate" == -* ]]; then
      continue
    fi
    if [[ "$candidate" == /* ]]; then
      resolved="$candidate"
    else
      resolved="$(resolve_path "$work" "$candidate")"
    fi
    if [[ -f "$resolved" && -r "$resolved" ]]; then
      first_hex="$(head -c 2 -- "$resolved" 2>/dev/null | od -An -tx1 2>/dev/null | tr -d ' \n' || true)"
      [[ "$first_hex" == "2321" ]] || continue
      content="$(head -c 65536 -- "$resolved" 2>/dev/null | tr -d '\0' || true)"
      content="$(join_continuations "$content")"
      if [[ "$content" == *DayZServer* ]]; then
        INSPECT_IS_DAYZ=1
        INSPECT_ARGS_TEXT="$exec_line"$'\n'"$content"
        return 0
      fi
    fi
  done
  return 1
}
be_get_key() {
  local file="$1" key="$2"
  awk -v key="$key" '
    { sub(/\r$/, "") }
    NF >= 2 && tolower($1) == tolower(key) {
      $1 = ""
      sub(/^[ \t]+/, "")
      sub(/[ \t]+$/, "")
      print
      exit
    }' "$file"
}

# --- Detect the DayZ service and server settings ---------------------------

SERVICE_RAW=""
if [[ -n "$SERVICE_OPT" ]]; then
  SERVICE_RAW="$SERVICE_OPT"
elif get_assigned DAYZ_SERVICE; then
  SERVICE_RAW="$GOT_VALUE"
fi

if [[ -z "$SERVICE_RAW" ]]; then
  collect_candidate_units
  DAYZ_CANDIDATES=()
  for unit in "${CANDIDATE_UNITS[@]}"; do
    if inspect_unit "$unit"; then
      if [[ "$INSPECT_IS_DAYZ" -eq 1 ]]; then
        DAYZ_CANDIDATES+=("$unit")
      fi
    fi
  done
  if [[ "${#DAYZ_CANDIDATES[@]}" -eq 0 ]]; then
    if [[ "$ASSUME_YES" -eq 1 ]]; then
      SERVICE_RAW=""
    else
      echo "No DayZ systemd service was found automatically."
      read -r -p "DayZ service name (leave empty if none) (DAYZ_SERVICE): " SERVICE_RAW || true
    fi
  elif [[ "${#DAYZ_CANDIDATES[@]}" -gt 1 ]]; then
    if [[ "$ASSUME_YES" -eq 1 ]]; then
      die "multiple DayZ services found (${DAYZ_CANDIDATES[*]}); use --service NAME (DAYZ_SERVICE)"
    fi
    echo "Multiple DayZ services found:"
    local_i=1
    for unit in "${DAYZ_CANDIDATES[@]}"; do
      echo "  $local_i) $unit"
      local_i=$((local_i + 1))
    done
    read -r -p "Choose a service number or name (DAYZ_SERVICE): " choice || die "missing required value: DAYZ_SERVICE"
    if [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#DAYZ_CANDIDATES[@]} )); then
      SERVICE_RAW="${DAYZ_CANDIDATES[$((choice - 1))]}"
    else
      SERVICE_RAW="$choice"
    fi
  else
    SERVICE_RAW="${DAYZ_CANDIDATES[0]}"
  fi
fi

if [[ -n "$SERVICE_RAW" && "$SERVICE_RAW" != *.service ]]; then
  SERVICE_UNIT="${SERVICE_RAW}.service"
else
  SERVICE_UNIT="$SERVICE_RAW"
fi

INSPECT_USER=""
INSPECT_WORKDIR=""
INSPECT_ARGS_TEXT=""
INSPECT_IS_DAYZ=0
if [[ -n "$SERVICE_UNIT" ]]; then
  if ! inspect_unit "$SERVICE_UNIT"; then
    if [[ -n "$SERVICE_OPT" ]]; then
      die "cannot read systemd unit: $SERVICE_UNIT (DAYZ_SERVICE)"
    fi
  fi
fi

DETECT_USER="$INSPECT_USER"
DETECT_WORKDIR="$INSPECT_WORKDIR"
ARGS_TEXT="$INSPECT_ARGS_TEXT"

if [[ -n "$DETECT_WORKDIR" && "$DETECT_WORKDIR" != /* ]]; then
  DETECT_WORKDIR="$(resolve_path "$ROOT" "$DETECT_WORKDIR")"
fi

if get_assigned DAYZ_USER && [[ -n "$GOT_VALUE" ]]; then
  DAYZ_USER="$GOT_VALUE"
elif [[ -n "$DETECT_USER" ]]; then
  DAYZ_USER="$DETECT_USER"
else
  DAYZ_USER="$(ask_value DAYZ_USER "DayZ user name")"
fi
DAYZ_GROUP="$(id -gn "$DAYZ_USER" 2>/dev/null || true)"
[[ -n "$DAYZ_GROUP" ]] || DAYZ_GROUP="$DAYZ_USER"

if get_assigned SERVER_DIR && [[ -n "$GOT_VALUE" ]]; then
  SERVER_DIR="$GOT_VALUE"
elif [[ -n "$DETECT_WORKDIR" ]]; then
  SERVER_DIR="$DETECT_WORKDIR"
else
  SERVER_DIR="$(ask_value SERVER_DIR "DayZ server directory")"
fi

CONFIG_ARG="$(extract_flag_value "$ARGS_TEXT" config || true)"
PROFILES_ARG="$(extract_flag_value "$ARGS_TEXT" profiles || true)"
BEPATH_ARG="$(extract_flag_value "$ARGS_TEXT" BEpath || true)"

if get_assigned SERVER_CFG && [[ -n "$GOT_VALUE" ]]; then
  SERVER_CFG="$GOT_VALUE"
elif [[ -n "$CONFIG_ARG" ]]; then
  SERVER_CFG="$(resolve_path "$SERVER_DIR" "$CONFIG_ARG")"
else
  SERVER_CFG="$(ask_value SERVER_CFG "DayZ server config file")"
fi
if [[ ! -f "$SERVER_CFG" ]]; then
  if [[ "$ASSUME_YES" -eq 1 ]]; then
    die "server config file not found: $SERVER_CFG (SERVER_CFG)"
  fi
  while [[ ! -f "$SERVER_CFG" ]]; do
    read -r -p "DayZ server config file (SERVER_CFG): " SERVER_CFG || die "server config file not found (SERVER_CFG)"
  done
fi

if get_assigned PROFILES_DIR && [[ -n "$GOT_VALUE" ]]; then
  PROFILES_DIR="$GOT_VALUE"
elif [[ -n "$PROFILES_ARG" ]]; then
  PROFILES_DIR="$(resolve_path "$SERVER_DIR" "$PROFILES_ARG")"
else
  PROFILES_DIR="$(ask_value PROFILES_DIR "DayZ profiles directory")"
fi

TEMPLATE="$(server_cfg_get "$SERVER_CFG" template || true)"
if get_assigned MISSION_DIR && [[ -n "$GOT_VALUE" ]]; then
  MISSION_DIR="$GOT_VALUE"
elif [[ -n "$TEMPLATE" ]]; then
  MISSION_DIR="${SERVER_DIR%/}/mpmissions/${TEMPLATE%/}"
else
  MISSION_DIR="$(ask_value MISSION_DIR "mission directory with init.c")"
fi

CFG_MAX_PLAYERS="$(server_cfg_get "$SERVER_CFG" maxPlayers || true)"
CFG_HOSTNAME="$(server_cfg_get "$SERVER_CFG" hostname || true)"
if get_assigned MAX_PLAYERS && [[ -n "$GOT_VALUE" ]]; then
  MAX_PLAYERS="$GOT_VALUE"
elif [[ -n "$CFG_MAX_PLAYERS" ]]; then
  MAX_PLAYERS="$CFG_MAX_PLAYERS"
else
  MAX_PLAYERS="$(ask_value MAX_PLAYERS "maximum player count")"
fi
if ! [[ "$MAX_PLAYERS" =~ ^[0-9]+$ && "$MAX_PLAYERS" -gt 0 ]]; then
  die "MAX_PLAYERS must be a positive integer"
fi

BE_PATH=""
BE_LOOKED=""
if [[ -n "$BEPATH_ARG" ]]; then
  BE_PATH="$(resolve_path "$SERVER_DIR" "$BEPATH_ARG")"
fi
BE_CFG=""
if [[ -n "$BE_PATH" ]]; then
  if [[ -d "$BE_PATH" ]]; then
    BE_LOOKED="${BE_PATH}/beserver_x64*.cfg"
    shopt -s nullglob
    be_files=("$BE_PATH"/beserver_x64*.cfg)
    shopt -u nullglob
    if [[ "${#be_files[@]}" -gt 0 ]]; then
      BE_CFG="${be_files[0]}"
    fi
  elif [[ -f "$BE_PATH" ]]; then
    BE_CFG="$BE_PATH"
    BE_LOOKED="$BE_PATH"
  elif [[ "$BE_PATH" == *.cfg ]]; then
    BE_LOOKED="$BE_PATH"
  else
    BE_LOOKED="${BE_PATH%/}/beserver_x64*.cfg"
  fi
fi
if [[ -z "$BE_CFG" && -z "$BE_PATH" ]]; then
  for be_dir in "${PROFILES_DIR%/}/battleye" "${SERVER_DIR%/}/battleye"; do
    BE_LOOKED="${BE_LOOKED:+${BE_LOOKED}, }${be_dir}/beserver_x64*.cfg"
    if [[ -d "$be_dir" ]]; then
      shopt -s nullglob
      be_files=("$be_dir"/beserver_x64*.cfg)
      shopt -u nullglob
      if [[ "${#be_files[@]}" -gt 0 ]]; then
        BE_CFG="${be_files[0]}"
        break
      fi
    fi
  done
fi
if [[ -n "$BE_CFG" ]]; then
  BE_LOOKED="$BE_CFG"
fi
[[ -n "$BE_LOOKED" ]] || BE_LOOKED="${PROFILES_DIR%/}/battleye/beserver_x64*.cfg, ${SERVER_DIR%/}/battleye/beserver_x64*.cfg"

RCON_PASSWORD=""
BE_RCON_PORT=""
RCON_OK=0
if [[ -n "$BE_CFG" ]]; then
  RCON_PASSWORD="$(be_get_key "$BE_CFG" RConPassword || true)"
  BE_RCON_PORT="$(be_get_key "$BE_CFG" RConPort || true)"
  if [[ -n "$RCON_PASSWORD" && "$BE_RCON_PORT" =~ ^[0-9]+$ \
    && "$BE_RCON_PORT" -ge 1 && "$BE_RCON_PORT" -le 65535 ]]; then
    RCON_OK=1
  fi
fi

if get_assigned RCON_PORT && [[ -n "$GOT_VALUE" ]]; then
  RCON_PORT="$GOT_VALUE"
elif [[ -n "$BE_RCON_PORT" && "$BE_RCON_PORT" =~ ^[0-9]+$ \
  && "$BE_RCON_PORT" -ge 1 && "$BE_RCON_PORT" -le 65535 ]]; then
  RCON_PORT="$BE_RCON_PORT"
else
  RCON_PORT="2310"
fi
if ! [[ "$RCON_PORT" =~ ^[0-9]+$ && "$RCON_PORT" -ge 1 && "$RCON_PORT" -le 65535 ]]; then
  die "RCON_PORT must be a number between 1 and 65535"
fi
if [[ "$RCON_OK" -ne 1 ]]; then
  RCON_PASSWORD=""
fi
pref_or_default() {
  local key="$1" default="$2" value=""
  if get_assigned "$key"; then
    value="$GOT_VALUE"
  fi
  if [[ -n "$value" ]]; then
    printf '%s' "$value"
  else
    printf '%s' "$default"
  fi
}

VALS[DAYZ_SERVICE]="$SERVICE_RAW"
VALS[DAYZ_USER]="$DAYZ_USER"
VALS[SERVER_DIR]="$SERVER_DIR"
VALS[SERVER_CFG]="$SERVER_CFG"
VALS[START_WAIT_SECONDS]="$(pref_or_default START_WAIT_SECONDS 360)"
if [[ -n "$BRIDGE_HOST_OPT" ]]; then
  VALS[BRIDGE_HOST]="$BRIDGE_HOST_OPT"
else
  VALS[BRIDGE_HOST]="$(pref_or_default BRIDGE_HOST 127.0.0.1)"
fi
VALS[BRIDGE_PORT]="$(pref_or_default BRIDGE_PORT 8799)"
VALS[BRIDGE_TOKEN_FILE]="$(pref_or_default BRIDGE_TOKEN_FILE "${CONFIG_DIR}/bridge-token")"
VALS[PROFILES_DIR]="$PROFILES_DIR"
VALS[MISSION_DIR]="$MISSION_DIR"
VALS[MAP_DIR]="$(pref_or_default MAP_DIR "$MAP_DIR_DEFAULT")"
VALS[HISTORY_DB]="$(pref_or_default HISTORY_DB "$HISTORY_DB_DEFAULT")"
VALS[LOG_FILE]="$(pref_or_default LOG_FILE "$LOG_FILE_DEFAULT")"
VALS[TIMEZONE]="$(pref_or_default TIMEZONE "")"
VALS[TRACK_DAYS]="$(pref_or_default TRACK_DAYS 30)"
VALS[MAX_PLAYERS]="$MAX_PLAYERS"
VALS[RCON_HOST]="$(pref_or_default RCON_HOST 127.0.0.1)"
VALS[RCON_PORT]="$RCON_PORT"
VALS[RCON_PASSWORD_FILE]="$(pref_or_default RCON_PASSWORD_FILE "${CONFIG_DIR}/rcon-password")"
if [[ -n "$WEB_HOST_OPT" ]]; then
  VALS[WEB_HOST]="$WEB_HOST_OPT"
else
  VALS[WEB_HOST]="$(pref_or_default WEB_HOST 127.0.0.1)"
fi
if [[ -n "$WEB_PORT_OPT" ]]; then
  VALS[WEB_PORT]="$WEB_PORT_OPT"
else
  VALS[WEB_PORT]="$(pref_or_default WEB_PORT 8795)"
fi
VALS[BRIDGE_URL]="$(pref_or_default BRIDGE_URL "http://127.0.0.1:${VALS[BRIDGE_PORT]}")"
HOSTNAME_DEFAULT="${CFG_HOSTNAME//\\/}"
if [[ -z "$HOSTNAME_DEFAULT" ]]; then
  HOSTNAME_DEFAULT="DayZ Server"
fi
VALS[SERVER_NAME]="$(pref_or_default SERVER_NAME "$HOSTNAME_DEFAULT")"
VALS[DEFAULT_LANG]="$(pref_or_default DEFAULT_LANG auto)"
VALS[COOKIE_SECURE]="$(pref_or_default COOKIE_SECURE 0)"

if ! [[ "${VALS[START_WAIT_SECONDS]}" =~ ^[0-9]+$ ]]; then
  die "START_WAIT_SECONDS must be a non-negative integer"
fi
if ! [[ "${VALS[BRIDGE_PORT]}" =~ ^[0-9]+$ && "${VALS[BRIDGE_PORT]}" -ge 1 && "${VALS[BRIDGE_PORT]}" -le 65535 ]]; then
  die "BRIDGE_PORT must be a number between 1 and 65535"
fi
if ! [[ "${VALS[WEB_PORT]}" =~ ^[0-9]+$ && "${VALS[WEB_PORT]}" -ge 1 && "${VALS[WEB_PORT]}" -le 65535 ]]; then
  die "WEB_PORT must be a number between 1 and 65535"
fi

BRIDGE_PORT="${VALS[BRIDGE_PORT]}"
BRIDGE_HOST="${VALS[BRIDGE_HOST]}"
WEB_PORT="${VALS[WEB_PORT]}"
WEB_HOST="${VALS[WEB_HOST]}"
BRIDGE_TOKEN_FILE="${VALS[BRIDGE_TOKEN_FILE]}"
RCON_PASSWORD_FILE="${VALS[RCON_PASSWORD_FILE]}"
MAP_DIR="${VALS[MAP_DIR]}"

echo "Detected configuration:"
echo "  DayZ service: ${SERVICE_UNIT:-none}"
echo "  DayZ user: $DAYZ_USER"
echo "  Server directory: $SERVER_DIR"
echo "  Server config: $SERVER_CFG"
echo "  Profiles directory: $PROFILES_DIR"
echo "  Mission directory: $MISSION_DIR"
echo "  Max players: $MAX_PLAYERS"
echo "  RCon port: $RCON_PORT"
echo "  Bridge address: ${VALS[BRIDGE_HOST]}:${VALS[BRIDGE_PORT]}"

if [[ ! "$ARGS_TEXT" =~ (^|[[:space:]])-adminlog([[:space:]]|$) ]]; then
  warn "the DayZ start arguments lack -adminlog; logbook and build history will stay mostly empty"
fi
if [[ "$RCON_OK" -ne 1 ]]; then
  warn "RCon is not configured or incomplete (looked at: $BE_LOOKED); kick, ban and messages will be unavailable (rcon_unavailable)"
fi

if [[ ! -d "$MISSION_DIR" || ! -f "$MISSION_DIR/init.c" ]]; then
  die "mission folder with init.c not found: $MISSION_DIR (MISSION_DIR)"
fi
if [[ ! -d "$PROFILES_DIR" ]]; then
  die "profiles folder not found: $PROFILES_DIR (PROFILES_DIR)"
fi

dayz_uid="$(id -u "$DAYZ_USER" 2>/dev/null || true)"
dayz_gid="$(id -g "$DAYZ_USER" 2>/dev/null || true)"
if ! python3 -I - "$PROFILES_DIR" "$dayz_uid" "$dayz_gid" <<'PY'
import os, sys
path, uid_s, gid_s = sys.argv[1], sys.argv[2], sys.argv[3]
st = os.stat(path)
if uid_s.isdigit() and gid_s.isdigit():
    uid, gid = int(uid_s), int(gid_s)
    mode = st.st_mode
    if uid == st.st_uid:
        ok = bool(mode & 0o200) and bool(mode & 0o100)
    elif gid == st.st_gid:
        ok = bool(mode & 0o020) and bool(mode & 0o010)
    else:
        ok = bool(mode & 0o002) and bool(mode & 0o001)
else:
    ok = os.access(path, os.W_OK | os.X_OK)
sys.exit(0 if ok else 1)
PY
then
  die "profiles folder is not writable for $DAYZ_USER: $PROFILES_DIR"
fi

TMP_INIT="$(mktemp)"
trap 'rm -f -- "$TMP_INIT"' EXIT
cp "$MISSION_DIR/init.c" "$TMP_INIT"
if ! python3 -I "$PROJECT_ROOT/tools/patch_init.py" apply "$TMP_INIT" "$PROJECT_ROOT/script/colony.c" ColonyMission >/dev/null 2>&1; then
  rm -f -- "$TMP_INIT"
  die "patch_init.py apply check failed on a copy of $MISSION_DIR/init.c"
fi
rm -f -- "$TMP_INIT"

check_port() {
  local host="$1" port="$2" unit="$3" label="$4" state
  if ! python3 -I - "$host" "$port" <<'PY'
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
family = socket.AF_INET6 if ":" in host else socket.AF_INET
sock = socket.socket(family, socket.SOCK_STREAM)
try:
    sock.bind((host, port))
except OSError:
    sys.exit(1)
finally:
    sock.close()
PY
  then
    state="$(systemctl show -p ActiveState --value "$unit" 2>/dev/null || true)"
    if [[ -z "$state" ]]; then
      state="$(systemctl is-active "$unit" 2>/dev/null || true)"
    fi
    if [[ "$state" != "active" && "$state" != "running" ]]; then
      die "$label port is already in use: $host:$port"
    fi
  fi
}

check_port "$BRIDGE_HOST" "$BRIDGE_PORT" "dayz-colony-admin-bridge.service" "Bridge"

NODE_BIN=""
if [[ "$WITH_WEB" -eq 1 || "$WEB_WAS_INSTALLED" -eq 1 ]]; then
  command -v node >/dev/null 2>&1 || die "node >= 20 is required for the web interface"
  command -v npm >/dev/null 2>&1 || die "npm is required for the web interface"
  node_version="$(node --version 2>/dev/null || true)"
  node_version="${node_version#v}"
  node_major="${node_version%%.*}"
  if ! [[ "$node_major" =~ ^[0-9]+$ && "$node_major" -ge 20 ]]; then
    die "node >= 20 is required for the web interface (found: ${node_version:-none})"
  fi
  NODE_BIN="$(command -v node)"
  check_port "$WEB_HOST" "$WEB_PORT" "dayz-colony-admin-web.service" "Web"
fi
[[ -n "$NODE_BIN" ]] || NODE_BIN="$(command -v node 2>/dev/null || echo node)"

server_cfg_edit() {
  local cfg="$1" mode="$2"
  python3 -I - "$cfg" "$mode" <<'PY'
import os
import re
import sys
import tempfile

path, mode = sys.argv[1], sys.argv[2]
with open(path, "rb") as fh:
    raw = fh.read()
bom = raw.startswith(b"\xef\xbb\xbf")
body = raw[3:] if bom else raw
text = body.decode("utf-8", errors="surrogateescape")
eol = "\r\n" if "\r\n" in text else "\n"
lines = text.splitlines(keepends=True)

depth = 0
in_block = False
depths = []
codes = []
for line in lines:
    depths.append(depth)
    out = []
    i = 0
    n = len(line)
    quote = None
    while i < n:
        c = line[i]
        if in_block:
            if c == "*" and i + 1 < n and line[i + 1] == "/":
                in_block = False
                out.append("  ")
                i += 2
            else:
                out.append(c if c in "\r\n" else " ")
                i += 1
        elif quote:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(line[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
        elif c == "/" and i + 1 < n and line[i + 1] == "/":
            while i < n and line[i] not in "\r\n":
                out.append(" ")
                i += 1
        elif c == "/" and i + 1 < n and line[i + 1] == "*":
            in_block = True
            out.append("  ")
            i += 2
        elif c in ('"', "'"):
            quote = c
            out.append(c)
            i += 1
        else:
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            out.append(c)
            i += 1
    codes.append("".join(out))

keys = ("adminLogPlacement", "adminLogBuildActions")
found = {k: [] for k in keys}
class_idx = None
for idx, code in enumerate(codes):
    if depths[idx] != 0:
        continue
    if class_idx is None and re.match(r"^[\t ]*class[\t ]+Missions\b", code, re.IGNORECASE):
        class_idx = idx
    for key in keys:
        match = re.match(
            r"^[\t ]*" + key + r"[\t ]*=[\t ]*([^;]*);?",
            code,
            re.IGNORECASE,
        )
        if match:
            found[key].append((idx, match.group(1).strip().strip("\"'")))

missing = [key for key in keys if not found[key]]
changed = {}
for key in keys:
    for idx, value in found[key]:
        if value == "1":
            continue
        orig = lines[idx]
        match = re.search(
            r"(?i)(" + key + r"[\t ]*=[\t ]*)([^;]*)(;)", orig
        )
        if match:
            changed[idx] = orig[:match.start()] + match.group(1) + "1" + match.group(3) + orig[match.end():]
        else:
            changed[idx] = re.sub(
                r"(?i)(" + key + r"[\t ]*=[\t ]*)[^;\r\n]*",
                lambda m: m.group(1) + "1",
                orig,
                count=1,
            )

if mode == "check":
    sys.exit(1 if (missing or changed) else 0)

missing_lines = [f"{key} = 1;{eol}" for key in missing]
new_lines = []
insert_idx = class_idx
for idx, line in enumerate(lines):
    if insert_idx is not None and idx == insert_idx:
        new_lines.extend(missing_lines)
    new_lines.append(changed.get(idx, line))
if insert_idx is None:
    if missing_lines:
        if new_lines and not new_lines[-1].endswith(("\n", "\r")):
            new_lines[-1] += eol
        new_lines.extend(missing_lines)

new_text = "".join(new_lines)
out = (b"\xef\xbb\xbf" if bom else b"") + new_text.encode("utf-8", errors="surrogateescape")
st = os.stat(path)
fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", dir=os.path.dirname(os.path.abspath(path)))
try:
    with os.fdopen(fd, "wb") as fh:
        fh.write(out)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, st.st_mode & 0o7777)
    try:
        os.chown(tmp, st.st_uid, st.st_gid)
    except PermissionError:
        pass
    os.replace(tmp, path)
except Exception:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PY
}

if server_cfg_edit "$SERVER_CFG" check; then
  CFG_NEEDS_EDIT=0
else
  CFG_NEEDS_EDIT=1
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[dry-run] install files into $LIB_DIR, units into $UNIT_DIR"
  echo "[dry-run] write config $CONFIG_FILE (existing values kept, missing keys added)"
  echo "[dry-run] create bridge token and RCon secret files only if missing"
  echo "[dry-run] back up mission to $BACKUP_FILE if no backup exists"
  if [[ "$CFG_NEEDS_EDIT" -eq 1 ]]; then
    echo "[dry-run] update adminLogPlacement and adminLogBuildActions in $SERVER_CFG"
  fi
  if [[ -n "$SERVICE_UNIT" ]]; then
    echo "[dry-run] install drop-in ${UNIT_DIR}/${SERVICE_UNIT}.d/50-colony-admin.conf"
    echo "[dry-run] enable watchdog timer"
  else
    echo "[dry-run] DAYZ_SERVICE is empty: no drop-in and no watchdog; run 'colony-admin prestart' before every server start"
  fi
  if [[ "$WITH_WEB" -eq 1 || "$WEB_WAS_INSTALLED" -eq 1 ]]; then
    echo "[dry-run] update web files and run npm ci --omit=dev; keep existing web-secrets.env"
  fi
  echo "[dry-run] daemon-reload, enable and restart bridge (and web), never the DayZ server"
  exit 0
fi

# --- Apply changes ---------------------------------------------------------

mkdir -p "$CONFIG_DIR" "$LIB_DIR" "$BIN_DIR" "$STATE_DIR" "$STATE_DIR/map" "$STATE_DIR/backup" "$UNIT_DIR"
chmod 750 "$CONFIG_DIR"
chmod 755 "$LIB_DIR" "$BIN_DIR"
chmod 750 "$STATE_DIR" "$STATE_DIR/map" "$STATE_DIR/backup"
chown root:"$DAYZ_GROUP" "$CONFIG_DIR"
chown root:root "$LIB_DIR" "$BIN_DIR"
chown "$DAYZ_USER:$DAYZ_GROUP" "$STATE_DIR" "$STATE_DIR/map" "$STATE_DIR/backup"
touch "$STATE_DIR/history.db" "$STATE_DIR/admin.log"
chmod 640 "$STATE_DIR/history.db" "$STATE_DIR/admin.log"
chown "$DAYZ_USER:$DAYZ_GROUP" "$STATE_DIR/history.db" "$STATE_DIR/admin.log"

write_config_env() {
  local target="$CONFIG_FILE" example="$SCRIPT_DIR/config.env.example"
  local args=() key overrides=""
  for key in "${CONFIG_KEYS[@]}"; do
    args+=("$key=${VALS[$key]:-}")
  done
  if [[ -n "$SERVICE_OPT" ]]; then
    overrides+="DAYZ_SERVICE=${VALS[DAYZ_SERVICE]}"$'\n'
  fi
  if [[ -n "$WEB_PORT_OPT" ]]; then
    overrides+="WEB_PORT=${VALS[WEB_PORT]}"$'\n'
  fi
  if [[ -n "$WEB_HOST_OPT" ]]; then
    overrides+="WEB_HOST=${VALS[WEB_HOST]}"$'\n'
  fi
  if [[ -n "$BRIDGE_HOST_OPT" ]]; then
    overrides+="BRIDGE_HOST=${VALS[BRIDGE_HOST]}"$'\n'
  fi
  COLONY_CONFIG_OVERRIDES="$overrides" python3 -I - "$target" "$example" "${args[@]}" <<'PY'
import os
import re
import sys
import tempfile

target, example = sys.argv[1], sys.argv[2]
values = {}
for item in sys.argv[3:]:
    key, _, value = item.partition("=")
    values[key] = value
overrides = {}
for item in os.environ.get("COLONY_CONFIG_OVERRIDES", "").splitlines():
    key, sep, value = item.partition("=")
    if sep:
        overrides[key] = value


def env_value(key, value):
    value = value.replace("\r", " ").replace("\n", " ")
    if value == "":
        return ""
    if re.fullmatch(r"[A-Za-z0-9_./:@%+,=~-]*", value):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped + '"'


def atomic_write(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


if os.path.exists(target):
    text = open(target, encoding="utf-8").read()
    changed = False
    secret_pattern = re.compile(
        r"(?m)^[ \t]*(?:BRIDGE_TOKEN|ADMIN_PASSWORD_HASH|SESSION_SECRET)[ \t]*=[^\r\n]*(?:\r?\n|$)"
    )
    if secret_pattern.search(text):
        text = secret_pattern.sub("", text)
        changed = True
    present = set(re.findall(r"(?m)^\s*([A-Za-z0-9_]+)\s*=", text))
    for key, value in overrides.items():
        pattern = re.compile(r"(?m)^[ \t]*" + re.escape(key) + r"[ \t]*=[^\r\n]*")
        new_line = f"{key}={env_value(key, value)}"
        if pattern.search(text):
            new_text = pattern.sub(lambda _m: new_line, text, count=1)
            if new_text != text:
                text = new_text
                changed = True
    additions = []
    for key in values:
        if key not in present and key not in overrides:
            additions.append(f"{key}={env_value(key, values[key])}")
    if additions:
        if text and not text.endswith("\n"):
            text += "\n"
        text += "\n".join(additions) + "\n"
        changed = True
    if changed:
        atomic_write(target, text.encode("utf-8"))
else:
    out = []
    emitted = set()
    with open(example, encoding="utf-8") as fh:
        for line in fh:
            match = re.match(r"^([A-Za-z0-9_]+)=", line)
            if match and match.group(1) in values:
                key = match.group(1)
                out.append(f"{key}={env_value(key, values[key])}\n")
                emitted.add(key)
            else:
                out.append(line)
    for key, value in values.items():
        if key not in emitted:
            out.append(f"{key}={env_value(key, value)}\n")
    atomic_write(target, "".join(out).encode("utf-8"))
PY
  chmod 644 "$CONFIG_FILE"
  chown root:root "$CONFIG_FILE"
}
write_config_env

create_secret_file() {
  local path="$1" value="$2" owner="$3" group="$4" mode="$5"
  local dir tmp
  dir="$(dirname "$path")"
  mkdir -p "$dir"
  tmp="$(mktemp "${dir}/.secret.XXXXXX")"
  printf '%s' "$value" > "$tmp"
  chmod "$mode" "$tmp"
  chown "$owner:$group" "$tmp"
  mv -f "$tmp" "$path"
}

if [[ ! -s "$BRIDGE_TOKEN_FILE" ]]; then
  bridge_token="$(python3 -I -c 'import secrets; print(secrets.token_hex(32))')"
  create_secret_file "$BRIDGE_TOKEN_FILE" "$bridge_token" root "$DAYZ_GROUP" 640
fi
if [[ -n "$RCON_PASSWORD" && -n "$RCON_PASSWORD_FILE" ]]; then
  create_secret_file "$RCON_PASSWORD_FILE" "$RCON_PASSWORD" root "$DAYZ_GROUP" 640
fi

if [[ ! -e "$BACKUP_FILE" ]]; then
  tmp_backup="${BACKUP_FILE}.tmp.$$"
  if tar czf "$tmp_backup" -C "$(dirname "$MISSION_DIR")" "$(basename "$MISSION_DIR")"; then
    chmod 640 "$tmp_backup"
    chown "$DAYZ_USER:$DAYZ_GROUP" "$tmp_backup"
    mv -f "$tmp_backup" "$BACKUP_FILE"
  else
    rm -f -- "$tmp_backup"
    die "could not back up the mission folder to $BACKUP_FILE"
  fi
fi

if [[ "$CFG_NEEDS_EDIT" -eq 1 ]]; then
  edit_cfg=0
  if [[ "$ASSUME_YES" -eq 1 ]]; then
    edit_cfg=1
  else
    ans=""
    read -r -p "Update adminLog options in $SERVER_CFG? [y/N] " ans || true
    if [[ "$ans" =~ ^[Yy]([Ee][Ss])?$ ]]; then
      edit_cfg=1
    fi
  fi
  if [[ "$edit_cfg" -eq 1 ]]; then
    if [[ ! -e "${SERVER_CFG}.bak" ]]; then
      cp -p "$SERVER_CFG" "${SERVER_CFG}.bak"
      echo "Backed up server config to ${SERVER_CFG}.bak"
    fi
    server_cfg_edit "$SERVER_CFG" edit
    echo "Updated adminLog options in $SERVER_CFG"
  else
    warn "server config was not changed; the logbook and builds may stay empty"
  fi
fi

install_lib_file() {
  local mode="$1" src="$2" dst="$3"
  install -m "$mode" "$src" "$dst"
}

shopt -s nullglob
for file in "$PROJECT_ROOT"/bridge/*.py; do
  base="$(basename "$file")"
  [[ "$base" == test_* ]] && continue
  install_lib_file 644 "$file" "$LIB_DIR/$base"
done
for file in "$PROJECT_ROOT"/script/*.c; do
  install_lib_file 644 "$file" "$LIB_DIR/$(basename "$file")"
done
shopt -u nullglob
install_lib_file 644 "$SCRIPT_DIR/lib.sh" "$LIB_DIR/lib.sh"
install_lib_file 644 "$PROJECT_ROOT/tools/patch_init.py" "$LIB_DIR/patch_init.py"
install_lib_file 644 "$PROJECT_ROOT/tools/render_map.py" "$LIB_DIR/render_map.py"
install_lib_file 755 "$SCRIPT_DIR/prestart.sh" "$LIB_DIR/prestart.sh"
install_lib_file 755 "$SCRIPT_DIR/watchdog.sh" "$LIB_DIR/watchdog.sh"
install_lib_file 755 "$SCRIPT_DIR/colony-admin" "$BIN_DIR/colony-admin"

version="$(python3 -I - "$PROJECT_ROOT/web/package.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    print(json.load(fh).get("version", ""))
PY
)"
printf '%s\n' "$version" > "$LIB_DIR/VERSION"
chmod 644 "$LIB_DIR/VERSION"

render_template() {
  local src="$1" dst="$2" mode="$3"
  python3 -I - "$src" "$dst" "$PYTHON_BIN" "$LIB_DIR" "$CONFIG_DIR" "$STATE_DIR" "$DAYZ_USER" "$DAYZ_GROUP" "$PROFILES_DIR" "$NODE_BIN" <<'PY'
import os, sys, tempfile
src, dst, python_bin, lib_dir, config_dir, state_dir, dayz_user, dayz_group, profiles, node_bin = sys.argv[1:11]
text = open(src, encoding="utf-8").read()
repl = {
    "@PYTHON@": python_bin,
    "@LIB_DIR@": lib_dir,
    "@CONFIG_DIR@": config_dir,
    "@STATE_DIR@": state_dir,
    "@DAYZ_USER@": dayz_user,
    "@DAYZ_GROUP@": dayz_group,
    "@PROFILES_DIR@": profiles,
    "@NODE@": node_bin,
}
for key, value in repl.items():
    text = text.replace(key, value)
directory = os.path.dirname(os.path.abspath(dst))
fd, tmp = tempfile.mkstemp(prefix=".unit.", dir=directory)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, dst)
except Exception:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PY
  chmod "$mode" "$dst"
}

render_template "$SCRIPT_DIR/dayz-colony-admin-bridge.service.in" "$UNIT_DIR/dayz-colony-admin-bridge.service" 644
if [[ -n "$SERVICE_UNIT" ]]; then
  render_template "$SCRIPT_DIR/dayz-colony-admin-watchdog.service.in" "$UNIT_DIR/dayz-colony-admin-watchdog.service" 644
  install_lib_file 644 "$SCRIPT_DIR/dayz-colony-admin-watchdog.timer" "$UNIT_DIR/dayz-colony-admin-watchdog.timer"
  dropin_dir="${UNIT_DIR}/${SERVICE_UNIT}.d"
  mkdir -p "$dropin_dir"
  printf '[Service]\nExecStartPre=-%s/prestart.sh\n' "$LIB_DIR" > "$dropin_dir/50-colony-admin.conf"
  chmod 644 "$dropin_dir/50-colony-admin.conf"
fi

WEB_INSTALLED=0
if [[ "$WITH_WEB" -eq 1 || "$WEB_WAS_INSTALLED" -eq 1 ]]; then
  WEB_INSTALLED=1
fi

if [[ "$WEB_INSTALLED" -eq 1 ]]; then
  stage="$(mktemp -d "${LIB_DIR}/.web.XXXXXX")"
  chmod 755 "$stage"
  if ! ( cd "$PROJECT_ROOT/web" && tar --exclude='./node_modules' --exclude='./test' --exclude='./mock-bridge.mjs' --exclude='./.env' -cf - . ) \
    | tar -C "$stage" -xf -; then
    rm -rf -- "$stage"
    die "could not copy web files"
  fi
  if ! ( cd "$stage" && npm ci --omit=dev ); then
    rm -rf -- "$stage"
    die "npm ci failed; the previous web files were kept"
  fi
  chmod -R u=rwX,go=rX "$stage"
  old_web=""
  if [[ -d "$LIB_DIR/web" ]]; then
    old_web="${LIB_DIR}/.web.old.$$"
    if ! mv "$LIB_DIR/web" "$old_web"; then
      rm -rf -- "$stage"
      die "could not replace the web files"
    fi
  fi
  if ! mv "$stage" "$LIB_DIR/web"; then
    if [[ -n "$old_web" && -d "$old_web" ]]; then
      mv "$old_web" "$LIB_DIR/web" || true
    fi
    rm -rf -- "$stage"
    die "could not replace the web files"
  fi
  if [[ -n "$old_web" && -d "$old_web" ]]; then
    rm -rf -- "$old_web"
  fi
fi

if [[ "$WEB_INSTALLED" -eq 1 ]]; then
  existing_hash=""
  if [[ -r "$CONFIG_DIR/web-secrets.env" ]]; then
    existing_hash="$(config_get "$CONFIG_DIR/web-secrets.env" ADMIN_PASSWORD_HASH || true)"
  fi
  if [[ -z "$existing_hash" ]]; then
    WEB_PASSWORD=""
    if [[ "$ASSUME_YES" -eq 1 ]]; then
      GENERATED_WEB_PASSWORD="$(python3 -I -c 'import secrets; print(secrets.token_urlsafe(18))')"
      WEB_PASSWORD="$GENERATED_WEB_PASSWORD"
    else
      while true; do
        if ! IFS= read -rs -p "Web admin password: " pw1; then
          echo
          die "no password read"
        fi
        echo >&2
        if ! IFS= read -rs -p "Repeat web admin password: " pw2; then
          echo
          die "no password read"
        fi
        echo >&2
        if [[ -z "$pw1" ]]; then
          echo "Password must not be empty." >&2
          continue
        fi
        if [[ "$pw1" != "$pw2" ]]; then
          echo "Passwords do not match." >&2
          continue
        fi
        WEB_PASSWORD="$pw1"
        break
      done
    fi

    hash_out="$(printf '%s\n' "$WEB_PASSWORD" | node "$LIB_DIR/web/tools/hash-password.mjs" --env)" \
      || die "password hashing failed"
    admin_hash=""
    session_secret=""
    while IFS= read -r line; do
      case "$line" in
        ADMIN_PASSWORD_HASH=*) admin_hash="${line#ADMIN_PASSWORD_HASH=}" ;;
        SESSION_SECRET=*) session_secret="${line#SESSION_SECRET=}" ;;
      esac
    done <<< "$hash_out"
    [[ -n "$admin_hash" && -n "$session_secret" ]] || die "password hashing returned no values"
    bridge_token="$(tr -d '\r\n' < "$BRIDGE_TOKEN_FILE")"
    tmp_secrets="$(mktemp "${CONFIG_DIR}/.web-secrets.XXXXXX")"
    {
      printf 'ADMIN_PASSWORD_HASH=%s\n' "$admin_hash"
      printf 'SESSION_SECRET=%s\n' "$session_secret"
      printf 'BRIDGE_TOKEN=%s\n' "$bridge_token"
    } > "$tmp_secrets"
    chmod 600 "$tmp_secrets"
    chown root:root "$tmp_secrets"
    mv -f "$tmp_secrets" "$CONFIG_DIR/web-secrets.env"
  fi

  if [[ "$WITH_WEB" -eq 1 || ! -f "$UNIT_DIR/dayz-colony-admin-web.service" ]]; then
    render_template "$SCRIPT_DIR/dayz-colony-admin-web.service.in" "$UNIT_DIR/dayz-colony-admin-web.service" 644
  fi
fi
systemctl daemon-reload
systemctl enable dayz-colony-admin-bridge.service
systemctl restart dayz-colony-admin-bridge.service
if [[ -n "$SERVICE_UNIT" ]]; then
  systemctl enable --now dayz-colony-admin-watchdog.timer
fi
if [[ "$WEB_INSTALLED" -eq 1 ]]; then
  systemctl enable dayz-colony-admin-web.service
  systemctl restart dayz-colony-admin-web.service
fi

if [[ "$BRIDGE_HOST" != "127."* && "$BRIDGE_HOST" != "localhost" && "$BRIDGE_HOST" != "::1" ]]; then
  echo "Hint: BRIDGE_HOST is not a loopback address ($BRIDGE_HOST); protect the port with a firewall or reverse proxy."
fi

if [[ -n "$SERVICE_UNIT" ]]; then
  echo "The admin script becomes active with the next restart of the DayZ server (restart it yourself)."
else
  echo "DAYZ_SERVICE is empty: no systemd drop-in and no watchdog were installed."
  echo "Run 'colony-admin prestart' before every DayZ server start."
fi
if [[ -n "$GENERATED_WEB_PASSWORD" ]]; then
  echo "Generated web admin password: $GENERATED_WEB_PASSWORD"
fi
