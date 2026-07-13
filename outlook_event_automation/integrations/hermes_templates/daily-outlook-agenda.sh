#!/usr/bin/env bash
set -euo pipefail
umask 077

HELPER="${OUTLOOK_MAIL_EVENTS_HELPER:-/opt/hermes-agent/home/bin/outlook-mail-events}"
HOURS="${OUTLOOK_MAIL_DIGEST_HOURS:-24}"
MAIL_LIMIT="${OUTLOOK_MAIL_DIGEST_LIMIT:-20}"
AGENDA_LIMIT="${OUTLOOK_AGENDA_LIMIT:-50}"

agenda_file="$(mktemp)"
mail_file="$(mktemp)"
trap 'rm -f "$agenda_file" "$mail_file"' EXIT

"$HELPER" agenda today "$AGENDA_LIMIT" >"$agenda_file"
"$HELPER" mail-digest "$HOURS" "$MAIL_LIMIT" >"$mail_file"

python3 - "$agenda_file" "$mail_file" <<'PY'
import json
import sys
from pathlib import Path


def markdown(path: str) -> str:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Outlook helper response must be a JSON object")
    if payload.get("error"):
        raise RuntimeError(f"Outlook helper returned an error: {payload['error']}")
    value = payload.get("markdown") or payload.get("text") or ""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Outlook helper response is missing markdown/text")
    return value.strip()


agenda = markdown(sys.argv[1])
mail_digest = markdown(sys.argv[2])
print("# 每日 Outlook 简报")
print()
print(agenda)
print()
print("---")
print()
print(mail_digest)
PY
