# shellcheck shell=bash
# Shared shell helpers for dayz-colony-admin scripts.

config_get() {
  local file="$1" key="$2" line k v out ch nxt i n quote trimmed
  [[ -r "$file" ]] || return 1
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    trimmed="${line#"${line%%[![:space:]]*}"}"
    [[ -z "$trimmed" ]] && continue
    [[ "${trimmed:0:1}" == "#" || "${trimmed:0:1}" == ";" ]] && continue
    [[ "$line" == *=* ]] || continue
    k="${line%%=*}"
    v="${line#*=}"
    k="${k#"${k%%[![:space:]]*}"}"
    k="${k%"${k##*[![:space:]]}"}"
    [[ "$k" == "$key" ]] || continue

    v="${v#"${v%%[![:space:]]*}"}"
    out=""
    quote=""
    i=0
    n=${#v}
    while (( i < n )); do
      ch="${v:i:1}"
      if [[ -n "$quote" ]]; then
        if [[ "$ch" == "\\" && $((i + 1)) -lt $n ]]; then
          nxt="${v:i+1:1}"
          out+="$nxt"
          i=$((i + 2))
          continue
        fi
        if [[ "$ch" == "$quote" ]]; then
          quote=""
          i=$((i + 1))
          break
        fi
        out+="$ch"
        i=$((i + 1))
      else
        if [[ -z "$out" && ( "$ch" == '"' || "$ch" == "'" ) ]]; then
          quote="$ch"
          i=$((i + 1))
          continue
        fi
        if [[ "$ch" == "\\" && $((i + 1)) -lt $n ]]; then
          nxt="${v:i+1:1}"
          out+="$nxt"
          i=$((i + 2))
          continue
        fi
        out+="$ch"
        i=$((i + 1))
      fi
    done
    if [[ -z "$quote" ]]; then
      out="${out%"${out##*[![:space:]]}"}"
    fi
    printf '%s' "$out"
    return 0
  done < "$file"
  return 1
}

server_cfg_get() {
  local file="$1" key="$2"
  python3 -I - "$file" "$key" <<'PY'
import sys


def main():
    path, key = sys.argv[1], sys.argv[2]
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or line.startswith("//"):
                    continue
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip().lower() != key.lower():
                    continue
                v = v.strip()
                if not v:
                    print("")
                    return
                if v[0] in "\"'":
                    quote = v[0]
                    out = []
                    i = 1
                    while i < len(v):
                        ch = v[i]
                        if ch == "\\" and i + 1 < len(v):
                            out.append(v[i + 1])
                            i += 2
                            continue
                        if ch == quote:
                            break
                        out.append(ch)
                        i += 1
                    print("".join(out))
                else:
                    print(v.split(";", 1)[0].strip())
                return
    except OSError:
        pass


main()
PY
}
