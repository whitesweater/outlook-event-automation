#!/usr/bin/env bash
set -euo pipefail

umask 077

readonly EXPECTED_APP_DIR="/opt/outlook-event-agent"
readonly EXPECTED_APP_USER="outlook-agent"
readonly EXPECTED_SERVICE_NAME="outlook-event-agent.service"
readonly EXPECTED_DIGEST_SERVICE_NAME="outlook-event-agent-digest.service"
readonly EXPECTED_DIGEST_TIMER_NAME="outlook-event-agent-digest.timer"
readonly EXPECTED_API_SERVICE_NAME="outlook-event-agent-api.service"

APP_DIR="${APP_DIR:-$EXPECTED_APP_DIR}"
APP_USER="${APP_USER:-$EXPECTED_APP_USER}"
SERVICE_NAME="${SERVICE_NAME:-$EXPECTED_SERVICE_NAME}"
DIGEST_SERVICE_NAME="${DIGEST_SERVICE_NAME:-$EXPECTED_DIGEST_SERVICE_NAME}"
DIGEST_TIMER_NAME="${DIGEST_TIMER_NAME:-$EXPECTED_DIGEST_TIMER_NAME}"
API_SERVICE_NAME="${API_SERVICE_NAME:-$EXPECTED_API_SERVICE_NAME}"

readonly SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
readonly SOURCE_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd -P)"
readonly SYSTEMD_DIR="/etc/systemd/system"

reject_mismatched_setting() {
  local name="$1"
  local actual="$2"
  local expected="$3"
  if [[ "$actual" != "$expected" ]]; then
    printf '%s must be %s because the bundled systemd units use that value; got %s.\n' \
      "$name" "$expected" "$actual" >&2
    exit 2
  fi
}

reject_mismatched_setting APP_DIR "$APP_DIR" "$EXPECTED_APP_DIR"
reject_mismatched_setting APP_USER "$APP_USER" "$EXPECTED_APP_USER"
reject_mismatched_setting SERVICE_NAME "$SERVICE_NAME" "$EXPECTED_SERVICE_NAME"
reject_mismatched_setting DIGEST_SERVICE_NAME "$DIGEST_SERVICE_NAME" "$EXPECTED_DIGEST_SERVICE_NAME"
reject_mismatched_setting DIGEST_TIMER_NAME "$DIGEST_TIMER_NAME" "$EXPECTED_DIGEST_TIMER_NAME"
reject_mismatched_setting API_SERVICE_NAME "$API_SERVICE_NAME" "$EXPECTED_API_SERVICE_NAME"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo bash $SCRIPT_DIR/install-systemd.sh" >&2
  exit 1
fi

required_source_files=(
  ".env.example"
  "config.example.json"
  "event_agent.py"
  "deploy/$SERVICE_NAME"
  "deploy/$DIGEST_SERVICE_NAME"
  "deploy/$DIGEST_TIMER_NAME"
  "deploy/$API_SERVICE_NAME"
)
for relative_path in "${required_source_files[@]}"; do
  if [[ ! -f "$SOURCE_DIR/$relative_path" ]]; then
    printf 'Required source file is missing: %s\n' "$SOURCE_DIR/$relative_path" >&2
    exit 1
  fi
done

if [[ -L "$APP_DIR" ]]; then
  printf 'Refusing to install through symlink: %s\n' "$APP_DIR" >&2
  exit 1
fi
if [[ -e "$APP_DIR" && ! -d "$APP_DIR" ]]; then
  printf 'Application path is not a directory: %s\n' "$APP_DIR" >&2
  exit 1
fi

getent group "$APP_USER" >/dev/null 2>&1 || groupadd --system "$APP_USER"
id "$APP_USER" >/dev/null 2>&1 || \
  useradd --system --gid "$APP_USER" --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"

install -d -o "$APP_USER" -g "$APP_USER" -m 0700 "$APP_DIR"
if [[ -L "$APP_DIR/data" ]]; then
  printf 'Refusing to use symlink as runtime data directory: %s\n' "$APP_DIR/data" >&2
  exit 1
fi
if [[ -e "$APP_DIR/data" && ! -d "$APP_DIR/data" ]]; then
  printf 'Runtime data path is not a directory: %s\n' "$APP_DIR/data" >&2
  exit 1
fi
install -d -o "$APP_USER" -g "$APP_USER" -m 0700 "$APP_DIR/data"
if [[ -L "$APP_DIR/deploy" ]]; then
  printf 'Refusing to use symlink as managed deployment directory: %s\n' "$APP_DIR/deploy" >&2
  exit 1
fi
if [[ -e "$APP_DIR/deploy" && ! -d "$APP_DIR/deploy" ]]; then
  printf 'Managed deployment path is not a directory: %s\n' "$APP_DIR/deploy" >&2
  exit 1
fi
install -d -o "$APP_USER" -g "$APP_USER" -m 0755 "$APP_DIR/deploy"

install_owned_file() {
  local source="$1"
  local destination="$2"
  local mode="$3"
  if [[ -L "$destination" ]]; then
    printf 'Refusing to replace managed symlink: %s\n' "$destination" >&2
    exit 1
  fi
  if [[ -e "$destination" && "$source" -ef "$destination" ]]; then
    chown "$APP_USER:$APP_USER" "$destination"
    chmod "$mode" "$destination"
    return
  fi
  install -o "$APP_USER" -g "$APP_USER" -m "$mode" "$source" "$destination"
}

# Copy only versioned runtime artifacts. In particular, do not synchronize or
# delete .env, config.local.json, OAuth/token files, or anything under data/.
install_owned_file "$SOURCE_DIR/event_agent.py" "$APP_DIR/event_agent.py" 0755
install_owned_file "$SOURCE_DIR/.env.example" "$APP_DIR/.env.example" 0644
install_owned_file "$SOURCE_DIR/config.example.json" "$APP_DIR/config.example.json" 0644
for unit_name in \
  "$SERVICE_NAME" \
  "$DIGEST_SERVICE_NAME" \
  "$DIGEST_TIMER_NAME" \
  "$API_SERVICE_NAME"; do
  install_owned_file "$SOURCE_DIR/deploy/$unit_name" "$APP_DIR/deploy/$unit_name" 0644
done

ensure_private_config() {
  local template="$1"
  local destination="$2"
  if [[ -L "$destination" ]]; then
    printf 'Refusing to manage configuration symlink: %s\n' "$destination" >&2
    exit 1
  fi
  if [[ -e "$destination" && ! -f "$destination" ]]; then
    printf 'Configuration path is not a regular file: %s\n' "$destination" >&2
    exit 1
  fi
  if [[ ! -e "$destination" ]]; then
    install -o "$APP_USER" -g "$APP_USER" -m 0600 "$template" "$destination"
  else
    chown "$APP_USER:$APP_USER" "$destination"
    chmod 0600 "$destination"
  fi
}

ensure_private_config "$SOURCE_DIR/config.example.json" "$APP_DIR/config.local.json"
ensure_private_config "$SOURCE_DIR/.env.example" "$APP_DIR/.env"

active_units=()
for unit_name in "$SERVICE_NAME" "$API_SERVICE_NAME" "$DIGEST_TIMER_NAME"; do
  if systemctl is-active --quiet "$unit_name"; then
    active_units+=("$unit_name")
  fi
done

for unit_name in \
  "$SERVICE_NAME" \
  "$DIGEST_SERVICE_NAME" \
  "$DIGEST_TIMER_NAME" \
  "$API_SERVICE_NAME"; do
  install -m 0644 "$SOURCE_DIR/deploy/$unit_name" "$SYSTEMD_DIR/$unit_name"
done

systemctl daemon-reload
systemctl enable "$SERVICE_NAME"

# A first installation remains stopped. Units that were already active are
# restarted so they pick up the new code and unit definitions.
for unit_name in "${active_units[@]}"; do
  systemctl restart "$unit_name"
done

cat <<EOF
Installed $SERVICE_NAME.

Next:
1. Edit $APP_DIR/config.local.json
2. Edit $APP_DIR/.env
3. Authorize calendar access, then start:
   sudo systemctl start $SERVICE_NAME
   journalctl -u $SERVICE_NAME -f
4. Optional daily digest after notifications are configured:
   sudo systemctl enable --now $DIGEST_TIMER_NAME
5. Optional local agent API after OUTLOOK_AGENT_API_TOKEN is configured:
   sudo systemctl enable --now $API_SERVICE_NAME
EOF
