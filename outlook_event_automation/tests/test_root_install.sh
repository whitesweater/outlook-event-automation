#!/usr/bin/env bash
set -euo pipefail

readonly TEST_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
readonly REPO_DIR="$(cd -- "$TEST_DIR/../.." && pwd -P)"
readonly TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

id() {
  if [[ "${1:-}" == "-u" ]]; then
    printf '0\n'
  elif [[ "${1:-}" == "-gn" ]]; then
    printf 'test-group\n'
  fi
  return 0
}

useradd() {
  printf 'unexpected useradd call\n' >&2
  return 1
}

chown() {
  return 0
}

systemctl() {
  printf '%s\n' "$*" >>"$SYSTEMCTL_LOG"
  case "${1:-}" in
    is-active)
      local unit="${*: -1}"
      [[ ",$ACTIVE_UNITS," == *",$unit,"* ]]
      ;;
    is-enabled)
      local unit="${*: -1}"
      [[ ",$ENABLED_UNITS," == *",$unit,"* ]]
      ;;
    restart)
      if [[ -n "${FAIL_RESTART_FILE:-}" && -e "$FAIL_RESTART_FILE" ]]; then
        rm -f "$FAIL_RESTART_FILE"
        return 55
      fi
      return 0
      ;;
    *)
      return 0
      ;;
  esac
}

export -f id useradd chown systemctl

prepare_case() {
  local name="$1"
  CASE_DIR="$TMP_DIR/$name"
  SOURCE_ROOT="$CASE_DIR/repo"
  APP_UNDER_TEST="$CASE_DIR/root/opt/outlook-event-agent"
  SYSTEMD_UNDER_TEST="$CASE_DIR/root/etc/systemd/system"
  SYSTEMCTL_LOG="$CASE_DIR/systemctl.log"
  mkdir -p "$CASE_DIR/root/opt" "$SYSTEMD_UNDER_TEST"
  cp -a "$REPO_DIR/." "$SOURCE_ROOT/"
  sed -i \
    -e "s|/opt/outlook-event-agent|$APP_UNDER_TEST|g" \
    -e "s|/etc/systemd/system|$SYSTEMD_UNDER_TEST|g" \
    "$SOURCE_ROOT/install.sh"
  : >"$SYSTEMCTL_LOG"
  ACTIVE_UNITS=""
  ENABLED_UNITS=""
  FAIL_RESTART_FILE=""
  export CASE_DIR SOURCE_ROOT APP_UNDER_TEST SYSTEMD_UNDER_TEST SYSTEMCTL_LOG
  export ACTIVE_UNITS ENABLED_UNITS FAIL_RESTART_FILE
}

run_installer() {
  SOURCE_DIR="$SOURCE_ROOT" \
    CODEX_HOME_OVERRIDE="$CASE_DIR/codex" \
    bash "$SOURCE_ROOT/install.sh" --no-skill
}

run_installer_with_skill() {
  SOURCE_DIR="$SOURCE_ROOT" \
    CODEX_HOME_OVERRIDE="$CASE_DIR/codex" \
    bash "$SOURCE_ROOT/install.sh"
}

write_old_units() {
  local unit
  for unit in \
    outlook-event-agent.service \
    outlook-event-agent-api.service \
    outlook-event-agent-digest.service \
    outlook-event-agent-digest.timer; do
    printf 'old unit: %s\n' "$unit" >"$SYSTEMD_UNDER_TEST/$unit"
  done
}

prepare_existing_app() {
  mkdir -p "$APP_UNDER_TEST/data" "$APP_UNDER_TEST/deploy"
  printf 'old code\n' >"$APP_UNDER_TEST/event_agent.py"
  printf 'preserved env\n' >"$APP_UNDER_TEST/.env"
  printf 'preserved config\n' >"$APP_UNDER_TEST/config.local.json"
  printf 'preserved sqlite\n' >"$APP_UNDER_TEST/data/events.sqlite3"
  printf 'preserved token\n' >"$APP_UNDER_TEST/data/custom-oauth-token.json"
  printf 'untrusted state\n' >"$APP_UNDER_TEST/custom-runtime-state.json"
  printf 'obsolete code\n' >"$APP_UNDER_TEST/obsolete_helper.py"
  # This file is service-user-owned in existing deployments and must not
  # control what survives an update. Deliberately omit obsolete_helper.py.
  printf '%s\n' event_agent.py deploy \
    >"$APP_UNDER_TEST/.outlook-event-automation-managed"
}

prepare_case successful-upgrade
prepare_existing_app
write_old_units
ACTIVE_UNITS="outlook-event-agent-digest.timer,outlook-event-agent.service,outlook-event-agent-api.service"
ENABLED_UNITS="outlook-event-agent.service"
export ACTIVE_UNITS ENABLED_UNITS
run_installer >/dev/null

grep -qx 'preserved env' "$APP_UNDER_TEST/.env"
grep -qx 'preserved config' "$APP_UNDER_TEST/config.local.json"
grep -qx 'preserved sqlite' "$APP_UNDER_TEST/data/events.sqlite3"
grep -qx 'preserved token' "$APP_UNDER_TEST/data/custom-oauth-token.json"
[[ ! -e "$APP_UNDER_TEST/custom-runtime-state.json" ]]
[[ ! -e "$APP_UNDER_TEST/obsolete_helper.py" ]]
[[ ! -e "$APP_UNDER_TEST/.outlook-event-automation-managed" ]]
cmp "$SOURCE_ROOT/outlook_event_automation/event_agent.py" "$APP_UNDER_TEST/event_agent.py"
grep -qx \
  'stop outlook-event-agent-digest.timer outlook-event-agent.service outlook-event-agent-api.service outlook-event-agent-digest.service' \
  "$SYSTEMCTL_LOG"
grep -qx \
  'restart outlook-event-agent-digest.timer outlook-event-agent.service outlook-event-agent-api.service' \
  "$SYSTEMCTL_LOG"

prepare_case promotion-failure
prepare_existing_app
write_old_units
ACTIVE_UNITS="outlook-event-agent.service"
ENABLED_UNITS="outlook-event-agent.service"
export ACTIVE_UNITS ENABLED_UNITS
MV_CALLS=0
mv() {
  MV_CALLS=$((MV_CALLS + 1))
  if [[ "$MV_CALLS" -eq 2 ]]; then
    return 97
  fi
  command mv "$@"
}
export MV_CALLS
export -f mv
set +e
run_installer >/dev/null 2>&1
status=$?
set -e
unset -f mv
if [[ "$status" -ne 97 ]]; then
  printf 'Promotion failure returned %s instead of 97.\n' "$status" >&2
  exit 1
fi
grep -qx 'old code' "$APP_UNDER_TEST/event_agent.py"
grep -qx 'preserved token' "$APP_UNDER_TEST/data/custom-oauth-token.json"
grep -qx 'old unit: outlook-event-agent.service' \
  "$SYSTEMD_UNDER_TEST/outlook-event-agent.service"
grep -qx 'restart outlook-event-agent.service' "$SYSTEMCTL_LOG"

prepare_case restart-failure
prepare_existing_app
write_old_units
ACTIVE_UNITS="outlook-event-agent.service,outlook-event-agent-api.service"
ENABLED_UNITS="outlook-event-agent.service"
FAIL_RESTART_FILE="$CASE_DIR/fail-restart-once"
touch "$FAIL_RESTART_FILE"
export ACTIVE_UNITS ENABLED_UNITS FAIL_RESTART_FILE
set +e
run_installer >/dev/null 2>&1
status=$?
set -e
if [[ "$status" -ne 55 ]]; then
  printf 'Restart failure returned %s instead of 55.\n' "$status" >&2
  exit 1
fi
grep -qx 'old code' "$APP_UNDER_TEST/event_agent.py"
grep -qx 'preserved sqlite' "$APP_UNDER_TEST/data/events.sqlite3"
grep -qx 'old unit: outlook-event-agent.service' \
  "$SYSTEMD_UNDER_TEST/outlook-event-agent.service"
[[ "$(grep -c '^restart outlook-event-agent.service outlook-event-agent-api.service$' "$SYSTEMCTL_LOG")" == "2" ]]
grep -qx 'enable outlook-event-agent.service' "$SYSTEMCTL_LOG"
grep -qx 'disable outlook-event-agent-api.service' "$SYSTEMCTL_LOG"

prepare_case first-install
run_installer >/dev/null
cmp "$SOURCE_ROOT/outlook_event_automation/.env.example" "$APP_UNDER_TEST/.env"
cmp "$SOURCE_ROOT/outlook_event_automation/config.example.json" \
  "$APP_UNDER_TEST/config.local.json"
[[ ! -e "$APP_UNDER_TEST/.outlook-event-automation-managed" ]]
if grep -Eq '^(stop|restart) ' "$SYSTEMCTL_LOG"; then
  echo 'First installation unexpectedly stopped or restarted a unit.' >&2
  exit 1
fi

prepare_case skill-install-excludes-cache
mkdir -p "$SOURCE_ROOT/skills/outlook-event-automation-ops/scripts/__pycache__"
printf 'generated bytecode\n' \
  >"$SOURCE_ROOT/skills/outlook-event-automation-ops/scripts/__pycache__/generated.pyc"
run_installer_with_skill >/dev/null
[[ -f "$CASE_DIR/codex/skills/outlook-event-automation-ops/SKILL.md" ]]
if find "$CASE_DIR/codex/skills/outlook-event-automation-ops" \
    \( -type d -name __pycache__ -o -type f -name '*.pyc' \) | grep -q .; then
  echo 'Skill installation copied generated Python cache.' >&2
  exit 1
fi

printf 'root installer tests passed\n'
