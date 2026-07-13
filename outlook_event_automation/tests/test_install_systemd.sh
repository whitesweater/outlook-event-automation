#!/usr/bin/env bash
set -euo pipefail

readonly TEST_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
readonly PROJECT_DIR="$(cd -- "$TEST_DIR/.." && pwd -P)"
readonly TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

readonly SOURCE_DIR="$TMP_DIR/source"
readonly APP_DIR_UNDER_TEST="$TMP_DIR/root/opt/outlook-event-agent"
readonly SYSTEMD_DIR_UNDER_TEST="$TMP_DIR/root/etc/systemd/system"
readonly SYSTEMCTL_LOG="$TMP_DIR/systemctl.log"

cp -a "$PROJECT_DIR/." "$SOURCE_DIR/"
sed -i \
  -e "s|/opt/outlook-event-agent|$APP_DIR_UNDER_TEST|g" \
  -e "s|/etc/systemd/system|$SYSTEMD_DIR_UNDER_TEST|g" \
  "$SOURCE_DIR/scripts/install-systemd.sh"
mkdir -p "$APP_DIR_UNDER_TEST/data" "$SYSTEMD_DIR_UNDER_TEST" "$TMP_DIR/run-cwd"

id() {
  if [[ "${1:-}" == "-u" ]]; then
    printf '0\n'
  fi
  return 0
}

getent() {
  return 0
}

groupadd() {
  printf 'unexpected groupadd call\n' >&2
  return 1
}

useradd() {
  printf 'unexpected useradd call\n' >&2
  return 1
}

chown() {
  return 0
}

install() {
  local args=()
  while (($#)); do
    case "$1" in
      -o|-g)
        shift 2
        ;;
      *)
        args+=("$1")
        shift
        ;;
    esac
  done
  /usr/bin/install "${args[@]}"
}

ACTIVE_UNITS=""
systemctl() {
  printf '%s\n' "$*" >>"$SYSTEMCTL_LOG"
  if [[ "${1:-}" == "is-active" ]]; then
    local unit="${*: -1}"
    [[ ",$ACTIVE_UNITS," == *",$unit,"* ]]
    return
  fi
  return 0
}

export SYSTEMCTL_LOG ACTIVE_UNITS
export -f id getent groupadd useradd chown install systemctl

printf 'preserved env\n' >"$APP_DIR_UNDER_TEST/.env"
printf 'preserved config\n' >"$APP_DIR_UNDER_TEST/config.local.json"
printf 'preserved state\n' >"$APP_DIR_UNDER_TEST/data/last_run.json"
printf 'preserved token\n' >"$APP_DIR_UNDER_TEST/data/oauth-token.json"
printf 'preserved root token\n' >"$APP_DIR_UNDER_TEST/oauth-token.json"
chmod 0644 "$APP_DIR_UNDER_TEST/.env" "$APP_DIR_UNDER_TEST/config.local.json"

(cd "$TMP_DIR/run-cwd" && bash "$SOURCE_DIR/scripts/install-systemd.sh" >/dev/null)

grep -qx 'preserved env' "$APP_DIR_UNDER_TEST/.env"
grep -qx 'preserved config' "$APP_DIR_UNDER_TEST/config.local.json"
grep -qx 'preserved state' "$APP_DIR_UNDER_TEST/data/last_run.json"
grep -qx 'preserved token' "$APP_DIR_UNDER_TEST/data/oauth-token.json"
grep -qx 'preserved root token' "$APP_DIR_UNDER_TEST/oauth-token.json"
[[ "$(stat -c '%a' "$APP_DIR_UNDER_TEST/.env")" == "600" ]]
[[ "$(stat -c '%a' "$APP_DIR_UNDER_TEST/config.local.json")" == "600" ]]
cmp "$SOURCE_DIR/event_agent.py" "$APP_DIR_UNDER_TEST/event_agent.py"
if grep -q '^restart ' "$SYSTEMCTL_LOG"; then
  echo "First installation unexpectedly restarted a unit." >&2
  exit 1
fi

printf '\n# upgrade marker\n' >>"$SOURCE_DIR/event_agent.py"
: >"$SYSTEMCTL_LOG"
ACTIVE_UNITS="outlook-event-agent.service,outlook-event-agent-api.service,outlook-event-agent-digest.timer"
export ACTIVE_UNITS
(cd "$TMP_DIR/run-cwd" && bash "$SOURCE_DIR/scripts/install-systemd.sh" >/dev/null)

cmp "$SOURCE_DIR/event_agent.py" "$APP_DIR_UNDER_TEST/event_agent.py"
grep -qx 'restart outlook-event-agent.service' "$SYSTEMCTL_LOG"
grep -qx 'restart outlook-event-agent-api.service' "$SYSTEMCTL_LOG"
grep -qx 'restart outlook-event-agent-digest.timer' "$SYSTEMCTL_LOG"
grep -qx 'preserved env' "$APP_DIR_UNDER_TEST/.env"
grep -qx 'preserved config' "$APP_DIR_UNDER_TEST/config.local.json"
grep -qx 'preserved state' "$APP_DIR_UNDER_TEST/data/last_run.json"
grep -qx 'preserved token' "$APP_DIR_UNDER_TEST/data/oauth-token.json"

set +e
APP_DIR="$TMP_DIR/unsupported" bash "$SOURCE_DIR/scripts/install-systemd.sh" >/dev/null 2>&1
status=$?
set -e
if [[ "$status" -ne 2 ]]; then
  printf 'Mismatched APP_DIR returned %s instead of 2.\n' "$status" >&2
  exit 1
fi

printf 'install-systemd tests passed\n'
