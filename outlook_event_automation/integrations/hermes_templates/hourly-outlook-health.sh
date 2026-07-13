#!/usr/bin/env bash
set -euo pipefail

HELPER="${OUTLOOK_MAIL_EVENTS_HELPER:-/opt/hermes-agent/home/bin/outlook-mail-events}"
NOW="$(date -Is)"
STATUS_FILE="$(mktemp)"
HEALTH_FILE="$(mktemp)"
ERROR_FILE="$(mktemp)"
trap 'rm -f "$STATUS_FILE" "$HEALTH_FILE" "$ERROR_FILE"' EXIT

for service in outlook-event-agent.service outlook-event-agent-api.service; do
  state="$(systemctl is-active "$service" 2>/dev/null || true)"
  printf '%s %s\n' "$service" "${state:-unknown}" >> "$STATUS_FILE"
done

health_ok=1
if ! "$HELPER" health > "$HEALTH_FILE" 2> "$ERROR_FILE"; then
  health_ok=0
fi

python3 - "$NOW" "$STATUS_FILE" "$HEALTH_FILE" "$ERROR_FILE" "$health_ok" <<'PYCODE'
import json
import sys
from pathlib import Path

now, status_path, health_path, error_path, health_ok_raw = sys.argv[1:]
service_issues = []
for line in Path(status_path).read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    service, _, state = line.partition(" ")
    if state.strip() != "active":
        service_issues.append(f"{service}: {state.strip() or 'unknown'}")

health_ok = health_ok_raw == "1"
health_issues = []
markdown = ""
if health_ok:
    raw = Path(health_path).read_text(encoding="utf-8")
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("health response must be a JSON object")
        report_payload = payload.get("payload") or {}
        if not isinstance(report_payload, dict):
            raise ValueError("health payload must be a JSON object")
        raw_issues = report_payload.get("issues") or []
        if not isinstance(raw_issues, list):
            raise ValueError("health issues must be a JSON array")
        health_issues = [str(item) for item in raw_issues]
        severity = str(payload.get("severity", "")).lower()
        markdown = payload.get("markdown") or raw
        if severity != "ok":
            health_issues.append(f"health severity={severity or 'missing'}")
    except Exception as exc:
        health_issues.append(f"health JSON parse failed: {exc}")
        markdown = raw[:2000]
else:
    error = Path(error_path).read_text(encoding="utf-8", errors="replace").strip()
    output = Path(health_path).read_text(encoding="utf-8", errors="replace").strip()
    health_issues.append("outlook-mail-events health command failed")
    markdown = "\n".join(part for part in [error, output] if part)[:2000]

if not service_issues and not health_issues:
    raise SystemExit(0)

print("## 邮件日历服务健康检查异常")
print()
print(f"- 检查时间：`{now}`")
if service_issues:
    print("- 异常服务：" + "; ".join(service_issues))
if health_issues:
    print("- 健康报告问题：" + "; ".join(str(item) for item in health_issues))
if markdown:
    print()
    print("### 原始健康报告")
    print(markdown)
PYCODE
