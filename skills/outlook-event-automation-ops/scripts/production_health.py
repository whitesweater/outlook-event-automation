#!/usr/bin/env python3
"""Perform a read-only local health check for an Outlook Event Automation deployment."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Check:
    level: str
    message: str


def add(checks: list[Check], level: str, message: str) -> None:
    checks.append(Check(level, message))


def parse_env_value(path: Path, key: str) -> str | None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() == key:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value or None
    return None


def file_hash(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def systemd_state(unit: str) -> tuple[dict[str, str], str | None]:
    command = [
        "systemctl",
        "show",
        unit,
        "--no-pager",
        "--property=LoadState,ActiveState,SubState,UnitFileState,ExecMainStatus,NRestarts,StateChangeTimestamp",
    ]
    try:
        result = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {}, str(exc)
    if result.returncode != 0:
        return {}, result.stderr.strip() or f"systemctl exited {result.returncode}"
    values: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return values, None


def api_health(url: str, token: str | None, timeout: float) -> tuple[dict[str, object], str | None]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(1024 * 1024)
            status = response.status
    except urllib.error.HTTPError as exc:
        return {"http_status": exc.code}, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {}, str(exc)
    summary: dict[str, object] = {"http_status": status}
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        summary["json"] = False
        return summary, "response is not valid JSON"
    summary["json"] = True
    if isinstance(payload, dict):
        summary["top_level_keys"] = sorted(str(key) for key in payload)[:40]
        for key in ("ok", "healthy", "status", "severity", "last_run_age_minutes"):
            value = payload.get(key)
            if isinstance(value, (bool, int, float)) or (isinstance(value, str) and len(value) <= 80):
                summary[key] = value
        nested = payload.get("payload")
        if isinstance(nested, dict):
            issues = nested.get("issues")
            actions = nested.get("actions")
            last_run = nested.get("last_run")
            notification_state = nested.get("notification_state")
            if isinstance(issues, list):
                summary["issue_count"] = len(issues)
            if isinstance(actions, dict):
                summary["actions"] = {
                    str(key): value
                    for key, value in actions.items()
                    if isinstance(value, (int, float))
                }
            if isinstance(last_run, dict):
                ran_at = last_run.get("ran_at")
                if isinstance(ran_at, str) and len(ran_at) <= 80:
                    summary["last_run_at"] = ran_at
            if isinstance(notification_state, dict):
                failures = notification_state.get("last_failure")
                if isinstance(failures, dict):
                    summary["notification_failure_types"] = len(failures)
    return summary, None


def display_url(url: str) -> str:
    """Return a URL without credentials, query parameters, or fragments."""
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port else ""
    except ValueError:
        return "<invalid-url>"
    return urllib.parse.urlunsplit((parsed.scheme, f"{host}{port}", parsed.path, "", ""))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, default=Path("/opt/outlook-event-agent"))
    parser.add_argument("--mode", choices=("local", "production"), default="local")
    parser.add_argument("--api-url", help="Health endpoint; defaults from safe API config fields")
    parser.add_argument("--api-token-env", default="OUTLOOK_AGENT_API_TOKEN")
    parser.add_argument("--token-from-env-file", action="store_true", help="Read only the API token from APP_DIR/.env without printing it")
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    app_dir = args.app_dir.resolve()
    checks: list[Check] = []
    facts: dict[str, object] = {"app_dir": str(app_dir), "mode": args.mode}
    required = ("event_agent.py", "config.local.json", ".env", "data")
    for relative in required:
        path = app_dir / relative
        exists = path.exists()
        level = "OK" if exists else ("ERROR" if args.mode == "production" else "WARN")
        add(checks, level, f"required path {'present' if exists else 'missing'}: {relative}")

    env_path = app_dir / ".env"
    if env_path.is_file():
        mode = stat.S_IMODE(env_path.stat().st_mode)
        facts["env_mode"] = oct(mode)
        add(checks, "OK" if mode & 0o077 == 0 else "WARN", f".env permissions are {oct(mode)} (group/other access should be zero)")

    config: dict[str, object] = {}
    config_path = app_dir / "config.local.json"
    if config_path.is_file():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("top-level config is not an object")
            config = loaded
            add(checks, "OK", "config.local.json is valid JSON (contents not printed)")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            add(checks, "ERROR", f"config.local.json is invalid: {exc}")

    source = config.get("source")
    calendar = config.get("calendar") if isinstance(config.get("calendar"), dict) else {}
    service = config.get("service") if isinstance(config.get("service"), dict) else {}
    api = config.get("api") if isinstance(config.get("api"), dict) else {}
    notifications = config.get("notifications") if isinstance(config.get("notifications"), dict) else {}
    facts["safe_config"] = {
        "source": source,
        "calendar_sink": calendar.get("sink"),
        "poll_seconds": service.get("poll_seconds"),
        "max_messages_per_poll": service.get("max_messages_per_poll"),
        "api_host": api.get("host"),
        "api_port": api.get("port"),
        "api_allow_write_actions": api.get("allow_write_actions"),
        "notifications_enabled": notifications.get("enabled"),
    }

    for relative in ("event_agent.py", "config.example.json", "deploy/outlook-event-agent.service", "deploy/outlook-event-agent-api.service"):
        path = app_dir / relative
        if path.is_file():
            facts.setdefault("selected_sha256", {})[relative] = file_hash(path)

    units = (
        ("outlook-event-agent.service", True),
        ("outlook-event-agent-api.service", True),
        ("outlook-event-agent-digest.timer", False),
    )
    unit_facts: dict[str, object] = {}
    for unit, required_unit in units:
        values, error = systemd_state(unit)
        if error:
            level = "ERROR" if args.mode == "production" and required_unit else "WARN"
            add(checks, level, f"cannot inspect {unit}: {error}")
            continue
        unit_facts[unit] = values
        active = values.get("ActiveState") == "active"
        level = "OK" if active else ("ERROR" if args.mode == "production" and required_unit else "WARN")
        add(checks, level, f"{unit}: load={values.get('LoadState')} active={values.get('ActiveState')} sub={values.get('SubState')} enabled={values.get('UnitFileState')} restarts={values.get('NRestarts')}")
    facts["systemd"] = unit_facts

    api_host = api.get("host") if isinstance(api.get("host"), str) else "127.0.0.1"
    if api_host in {"0.0.0.0", "::"}:
        api_host = "127.0.0.1"
    api_port = api.get("port") if isinstance(api.get("port"), int) else 8791
    api_url = args.api_url or f"http://{api_host}:{api_port}/health"
    shown_api_url = display_url(api_url)
    token = os.environ.get(args.api_token_env)
    if not token and args.token_from_env_file:
        token = parse_env_value(env_path, args.api_token_env)
    summary, error = api_health(api_url, token, args.timeout)
    facts["api_health"] = summary
    if error:
        level = "ERROR" if args.mode == "production" else "WARN"
        add(checks, level, f"API health failed at {shown_api_url}: {error}; token supplied={bool(token)}")
    else:
        unhealthy = summary.get("severity") == "error" or summary.get("healthy") is False or summary.get("ok") is False
        level = "ERROR" if unhealthy and args.mode == "production" else ("WARN" if unhealthy else "OK")
        add(checks, level, f"API health responded at {shown_api_url}; service_unhealthy={unhealthy}; token supplied={bool(token)}")

    if args.json:
        print(json.dumps({"facts": facts, "checks": [check.__dict__ for check in checks]}, indent=2, ensure_ascii=False))
    else:
        print(f"Application: {app_dir}")
        print(json.dumps(facts, indent=2, ensure_ascii=False))
        for check in checks:
            print(f"{check.level}: {check.message}")
    return 1 if any(check.level == "ERROR" for check in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
