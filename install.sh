#!/usr/bin/env bash
set -Eeuo pipefail

REPO="${REPO:-whitesweater/outlook-event-automation}"
REF="${REF:-main}"
APP_DIR="${APP_DIR:-/opt/outlook-event-agent}"
APP_USER="${APP_USER:-outlook-agent}"
SOURCE_DIR="${SOURCE_DIR:-}"
CODEX_HOME_OVERRIDE="${CODEX_HOME_OVERRIDE:-}"
INSTALL_CODEX_SKILL="${INSTALL_CODEX_SKILL:-1}"
DRY_RUN=0
umask 077

usage() {
  cat <<'EOF'
Install or update Outlook Event Automation and its Codex operations skill.

Usage:
  install.sh [--dry-run] [--no-skill] [--ref REF] [--app-dir PATH]

Environment:
  REPO                    GitHub owner/repository (default: whitesweater/outlook-event-automation)
  REF                     Git branch, tag, or commit (default: main)
  APP_DIR                 Must remain /opt/outlook-event-agent (systemd contract)
  APP_USER                Must remain outlook-agent (systemd contract)
  SOURCE_DIR              Use an existing repository checkout instead of GitHub
  CODEX_HOME_OVERRIDE     Explicit Codex home for skill installation
  INSTALL_CODEX_SKILL     Set to 0 to skip installing the Codex skill

The installer never overwrites .env, config.local.json, OAuth tokens, SQLite
databases, or runtime state. New installations are prepared and enabled but are
not started until credentials and OAuth authorization are configured.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --no-skill)
      INSTALL_CODEX_SKILL=0
      shift
      ;;
    --ref)
      [[ $# -ge 2 ]] || { echo "--ref requires a value" >&2; exit 64; }
      REF="$2"
      shift 2
      ;;
    --app-dir)
      [[ $# -ge 2 ]] || { echo "--app-dir requires a value" >&2; exit 64; }
      APP_DIR="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 64
      ;;
  esac
done

log() {
  printf '[outlook-event-automation] %s\n' "$*"
}

fail() {
  printf '[outlook-event-automation] ERROR: %s\n' "$*" >&2
  exit 1
}

[[ "$APP_DIR" == "/opt/outlook-event-agent" ]] || \
  fail "APP_DIR must be /opt/outlook-event-agent because the shipped systemd units use that path"
[[ "$APP_USER" == "outlook-agent" ]] || \
  fail "APP_USER must be outlook-agent because the shipped systemd units use that account"

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "Required command not found: $1"
}

resolve_codex_home() {
  if [[ -n "$CODEX_HOME_OVERRIDE" ]]; then
    printf '%s\n' "$CODEX_HOME_OVERRIDE"
    return
  fi

  if [[ -n "${CODEX_HOME:-}" ]]; then
    printf '%s\n' "$CODEX_HOME"
    return
  fi

  if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
    local user_home
    user_home="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
    [[ -n "$user_home" ]] || fail "Could not resolve home directory for $SUDO_USER"
    printf '%s/.codex\n' "$user_home"
    return
  fi

  printf '%s\n' "${HOME}/.codex"
}

copy_application_source() {
  local source_app="$1"
  local target="$2"
  mkdir -p "$target"
  tar -C "$source_app" \
    --exclude='./.env' \
    --exclude='./config.local.json' \
    --exclude='./data' \
    --exclude='./__pycache__' \
    --exclude='*.pyc' \
    -cf - . | tar -C "$target" -xf -
  mkdir -p "$target/data"
  touch "$target/data/.gitkeep"
}

copy_preserved_state() {
  local old_app="$1"
  local target="$2"
  local preserved

  # The service account owns the deployed tree, so no file in the old
  # application root is a trusted allowlist. Carry forward only the documented
  # runtime state; all code, helpers, docs, and units come from the new source.
  for preserved in .env config.local.json; do
    if [[ -f "$old_app/$preserved" ]]; then
      cp -a -- "$old_app/$preserved" "$target/$preserved"
    fi
  done
  if [[ -d "$old_app/data" ]]; then
    rm -rf -- "$target/data"
    cp -a -- "$old_app/data" "$target/data"
  fi
}

array_contains() {
  local needle="$1"
  shift
  local item
  for item in "$@"; do
    [[ "$item" == "$needle" ]] && return 0
  done
  return 1
}

require_command tar
require_command python3

download_dir=""
stage_dir=""
unit_backup_dir=""
skill_stage=""
source_root=""
if [[ -n "$SOURCE_DIR" ]]; then
  source_root="$(cd "$SOURCE_DIR" && pwd)"
else
  require_command curl
  download_dir="$(mktemp -d)"
  archive="$download_dir/source.tar.gz"
  log "Downloading $REPO at $REF"
  curl --fail --silent --show-error --location --retry 3 \
    "https://github.com/${REPO}/archive/${REF}.tar.gz" \
    --output "$archive"
  mkdir -p "$download_dir/source"
  tar -xzf "$archive" -C "$download_dir/source" --strip-components=1
  source_root="$download_dir/source"
fi

cleanup() {
  local path
  for path in "$download_dir" "$stage_dir" "$unit_backup_dir" "$skill_stage"; do
    if [[ -n "$path" && -d "$path" ]]; then
      rm -rf -- "$path"
    fi
  done
}
trap cleanup EXIT

source_app="$source_root/outlook_event_automation"
source_skill="$source_root/skills/outlook-event-automation-ops"
[[ -f "$source_app/event_agent.py" ]] || fail "Missing $source_app/event_agent.py"
[[ -f "$source_app/config.example.json" ]] || fail "Missing config.example.json"
[[ -f "$source_app/.env.example" ]] || fail "Missing .env.example"
[[ -f "$source_app/deploy/outlook-event-agent.service" ]] || fail "Missing systemd units"
if [[ "$INSTALL_CODEX_SKILL" == "1" ]]; then
  [[ -f "$source_skill/SKILL.md" ]] || fail "Missing Codex operations skill"
fi

python3 -m py_compile "$source_app/event_agent.py"

codex_home="$(resolve_codex_home)"
skill_target="$codex_home/skills/outlook-event-automation-ops"

if [[ "$DRY_RUN" == "1" ]]; then
  log "Dry run passed; source layout and Python syntax are valid."
  log "Would install service files into $APP_DIR for user $APP_USER."
  if [[ "$INSTALL_CODEX_SKILL" == "1" ]]; then
    log "Would install Codex skill into $skill_target."
  fi
  log "Would preserve existing secrets, OAuth tokens, SQLite data, and runtime state."
  exit 0
fi

[[ "$(id -u)" -eq 0 ]] || fail "Run as root (for example: curl ... | sudo bash)"
require_command systemctl
require_command install
require_command getent

app_parent="$(dirname "$APP_DIR")"
mkdir -p "$app_parent"
stage_dir="$(mktemp -d "${app_parent}/.outlook-event-agent.XXXXXX")"
backup_dir=""
skill_backup=""
old_app_moved=0
app_promoted=0
units_changed=0
enable_state_changed=0
service_state_changed=0
skill_changed=0
skill_had_previous=0

copy_application_source "$source_app" "$stage_dir"

if [[ -L "$APP_DIR" ]]; then
  fail "Refusing to install through symlink: $APP_DIR"
fi
if [[ -e "$APP_DIR" && ! -d "$APP_DIR" ]]; then
  fail "Application path is not a directory: $APP_DIR"
fi
if [[ -d "$APP_DIR" ]]; then
  for preserved in .env config.local.json; do
    if [[ -L "$APP_DIR/$preserved" ]]; then
      fail "Refusing to preserve symlinked runtime path: $APP_DIR/$preserved"
    fi
    if [[ -e "$APP_DIR/$preserved" && ! -f "$APP_DIR/$preserved" ]]; then
      fail "Preserved runtime path is not a regular file: $APP_DIR/$preserved"
    fi
  done
  if [[ -L "$APP_DIR/data" ]]; then
    fail "Refusing to preserve symlinked runtime path: $APP_DIR/data"
  fi
  if [[ -e "$APP_DIR/data" && ! -d "$APP_DIR/data" ]]; then
    fail "Preserved runtime path is not a directory: $APP_DIR/data"
  fi
fi

id "$APP_USER" >/dev/null 2>&1 || \
  useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
python3 -m py_compile "$stage_dir/event_agent.py"

managed_units=(
  outlook-event-agent.service
  outlook-event-agent-api.service
  outlook-event-agent-digest.service
  outlook-event-agent-digest.timer
)
restartable_units=(
  outlook-event-agent-digest.timer
  outlook-event-agent.service
  outlook-event-agent-api.service
)
active_units=()
for unit in "${restartable_units[@]}"; do
  if systemctl is-active --quiet "$unit"; then
    active_units+=("$unit")
  fi
done

enable_managed_units=(outlook-event-agent.service outlook-event-agent-api.service)
previously_enabled_units=()
for unit in "${enable_managed_units[@]}"; do
  if systemctl is-enabled --quiet "$unit"; then
    previously_enabled_units+=("$unit")
  fi
done

unit_backup_dir="$(mktemp -d "${app_parent}/.outlook-event-agent.units.XXXXXX")"
mkdir -p "$unit_backup_dir/present"
for unit in "${managed_units[@]}"; do
  unit_path="/etc/systemd/system/$unit"
  if [[ -e "$unit_path" || -L "$unit_path" ]]; then
    cp -a -- "$unit_path" "$unit_backup_dir/$unit"
    touch "$unit_backup_dir/present/$unit"
  fi
done

rollback() {
  local exit_code=$?
  local unit unit_path
  trap - ERR
  set +e
  log "Installation failed; restoring the previous deployment."

  if [[ "$service_state_changed" == "1" && ${#active_units[@]} -gt 0 ]]; then
    systemctl stop "${active_units[@]}" >/dev/null 2>&1
  fi

  if [[ "$app_promoted" == "1" ]]; then
    rm -rf -- "$APP_DIR"
  fi
  if [[ "$old_app_moved" == "1" && -n "$backup_dir" && -d "$backup_dir" ]]; then
    mv "$backup_dir" "$APP_DIR"
    old_app_moved=0
  fi

  if [[ "$units_changed" == "1" ]]; then
    for unit in "${managed_units[@]}"; do
      unit_path="/etc/systemd/system/$unit"
      rm -rf -- "$unit_path"
      if [[ -e "$unit_backup_dir/present/$unit" ]]; then
        cp -a -- "$unit_backup_dir/$unit" "$unit_path"
      fi
    done
    systemctl daemon-reload >/dev/null 2>&1
  fi

  if [[ "$enable_state_changed" == "1" ]]; then
    for unit in "${enable_managed_units[@]}"; do
      if array_contains "$unit" "${previously_enabled_units[@]}"; then
        systemctl enable "$unit" >/dev/null 2>&1
      else
        systemctl disable "$unit" >/dev/null 2>&1
      fi
    done
  fi

  if [[ "$skill_changed" == "1" ]]; then
    rm -rf -- "$skill_target"
    if [[ "$skill_had_previous" == "1" && -n "$skill_backup" && \
          ( -e "$skill_backup" || -L "$skill_backup" ) ]]; then
      mv "$skill_backup" "$skill_target"
      skill_had_previous=0
    fi
  fi

  if [[ "$service_state_changed" == "1" && ${#active_units[@]} -gt 0 ]]; then
    if ! systemctl restart "${active_units[@]}" >/dev/null 2>&1; then
      log "WARNING: previous files were restored, but one or more previously active units did not restart."
    fi
  fi
  exit "$exit_code"
}
trap rollback ERR

service_state_changed=1
quiesce_units=()
for unit in \
  outlook-event-agent-digest.timer \
  outlook-event-agent.service \
  outlook-event-agent-api.service \
  outlook-event-agent-digest.service; do
  if [[ -e "$unit_backup_dir/present/$unit" ]] || array_contains "$unit" "${active_units[@]}"; then
    quiesce_units+=("$unit")
  fi
done
if [[ ${#quiesce_units[@]} -gt 0 ]]; then
  systemctl stop "${quiesce_units[@]}"
fi

if [[ -d "$APP_DIR" ]]; then
  backup_dir="$(mktemp -d "${app_parent}/.outlook-event-agent.backup.XXXXXX")"
  rmdir "$backup_dir"
  mv "$APP_DIR" "$backup_dir"
  old_app_moved=1
  copy_preserved_state "$backup_dir" "$stage_dir"
fi

if [[ ! -f "$stage_dir/config.local.json" ]]; then
  cp "$stage_dir/config.example.json" "$stage_dir/config.local.json"
fi
if [[ ! -f "$stage_dir/.env" ]]; then
  cp "$stage_dir/.env.example" "$stage_dir/.env"
fi
chmod 0600 "$stage_dir/config.local.json" "$stage_dir/.env"
mkdir -p "$stage_dir/data"
chown -R "$APP_USER:$APP_USER" "$stage_dir"
python3 -m py_compile "$stage_dir/event_agent.py"

mv "$stage_dir" "$APP_DIR"
stage_dir=""
app_promoted=1

units_changed=1
install -m 0644 "$APP_DIR/deploy/outlook-event-agent.service" /etc/systemd/system/outlook-event-agent.service
install -m 0644 "$APP_DIR/deploy/outlook-event-agent-api.service" /etc/systemd/system/outlook-event-agent-api.service
install -m 0644 "$APP_DIR/deploy/outlook-event-agent-digest.service" /etc/systemd/system/outlook-event-agent-digest.service
install -m 0644 "$APP_DIR/deploy/outlook-event-agent-digest.timer" /etc/systemd/system/outlook-event-agent-digest.timer
systemctl daemon-reload
enable_state_changed=1
systemctl enable outlook-event-agent.service outlook-event-agent-api.service >/dev/null

if [[ ${#active_units[@]} -gt 0 ]]; then
  systemctl restart "${active_units[@]}"
  log "Restarted previously active services: ${active_units[*]}"
fi

if [[ "$INSTALL_CODEX_SKILL" == "1" ]]; then
  skill_parent="$(dirname "$skill_target")"
  codex_home_created=0
  skill_parent_created=0
  [[ -d "$codex_home" ]] || codex_home_created=1
  [[ -d "$skill_parent" ]] || skill_parent_created=1
  mkdir -p "$skill_parent"
  if [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != "root" ]]; then
    skill_group="$(id -gn "$SUDO_USER")"
    [[ "$codex_home_created" == "0" ]] || chown "$SUDO_USER:$skill_group" "$codex_home"
    [[ "$skill_parent_created" == "0" ]] || chown "$SUDO_USER:$skill_group" "$skill_parent"
  fi
  skill_stage="$(mktemp -d "${skill_parent}/.outlook-event-automation-ops.XXXXXX")"
  tar -C "$source_skill" \
    --exclude='./__pycache__' \
    --exclude='*/__pycache__' \
    --exclude='*.pyc' \
    -cf - . | tar -C "$skill_stage" -xf -
  if [[ -e "$skill_target" || -L "$skill_target" ]]; then
    skill_backup="$(mktemp -d "${skill_parent}/.outlook-event-automation-ops.backup.XXXXXX")"
    rmdir "$skill_backup"
    mv "$skill_target" "$skill_backup"
    skill_had_previous=1
    skill_changed=1
  else
    skill_changed=1
  fi
  mv "$skill_stage" "$skill_target"
  skill_stage=""
  if [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != "root" ]]; then
    chown -R "$SUDO_USER:$skill_group" "$skill_target"
  fi
  log "Installed Codex skill: $skill_target"
fi

if [[ -n "$backup_dir" && -d "$backup_dir" ]]; then
  rm -rf -- "$backup_dir"
  old_app_moved=0
fi
if [[ -n "$skill_backup" && ( -e "$skill_backup" || -L "$skill_backup" ) ]]; then
  rm -rf -- "$skill_backup"
  skill_had_previous=0
fi
trap - ERR

log "Installed application: $APP_DIR"
log "Next: edit $APP_DIR/config.local.json and $APP_DIR/.env, then run OAuth authorization."
log "After configuration: sudo systemctl start outlook-event-agent outlook-event-agent-api"
log "For Agent-guided operations, invoke: \$outlook-event-automation-ops"
