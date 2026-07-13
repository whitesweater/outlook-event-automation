#!/usr/bin/env python3
"""Read-only structural, documentation, Git, and origin audit for this project."""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Finding:
    level: str
    message: str


REQUIRED = (
    "README.md",
    "docs/index.html",
    "outlook_event_automation/README.md",
    "outlook_event_automation/event_agent.py",
    "outlook_event_automation/config.example.json",
    "outlook_event_automation/.env.example",
    "outlook_event_automation/scripts/install-systemd.sh",
    "outlook_event_automation/integrations/hermes.md",
    "outlook_event_automation/integrations/lightvela.md",
    "skills/outlook-event-automation-ops/SKILL.md",
    "skills/outlook-event-automation-ops/agents/openai.yaml",
)

UNSAFE_TRACKED_NAMES = {".env", "config.local.json", "last_run.json", "notification_state.json"}
UNSAFE_SUFFIXES = {".sqlite", ".sqlite3", ".db", ".log"}


def run_git(root: Path, *args: str, timeout: int = 15) -> subprocess.CompletedProcess[str]:
    command = ["git", "--no-optional-locks", "-C", str(root), *args]
    try:
        return subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 124, "", "Git command timed out")
    except OSError as exc:
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def safe_remote_url(value: str) -> str:
    """Remove embedded credentials and query/fragment data from a Git URL."""
    if "://" not in value:
        if "@" in value and ":" in value:
            _, remainder = value.split("@", 1)
            host, path = remainder.split(":", 1)
            return f"ssh://{host}/{path}"
        return value
    try:
        parsed = urllib.parse.urlsplit(value)
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port else ""
        return urllib.parse.urlunsplit((parsed.scheme, f"{host}{port}", parsed.path, "", ""))
    except ValueError:
        return "<configured-remote>"


def find_root(start: Path) -> Path | None:
    for candidate in (start, *start.parents):
        if (candidate / ".git").exists() and (candidate / "outlook_event_automation/event_agent.py").is_file():
            return candidate
    return None


def compile_python(path: Path) -> str | None:
    try:
        source = path.read_text(encoding="utf-8")
        ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, UnicodeError) as exc:
        return str(exc)
    return None


def contains_all(path: Path, needles: tuple[str, ...]) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return list(needles)
    return [needle for needle in needles if needle not in text]


def audit(root: Path, check_origin: bool) -> tuple[list[Finding], dict[str, object]]:
    findings: list[Finding] = []
    facts: dict[str, object] = {"repo_root": str(root)}

    for relative in REQUIRED:
        if not (root / relative).is_file():
            findings.append(Finding("ERROR", f"missing required file: {relative}"))

    for relative in ("outlook_event_automation/event_agent.py", "outlook_event_automation/test_event_agent.py"):
        path = root / relative
        if path.is_file():
            error = compile_python(path)
            if error:
                findings.append(Finding("ERROR", f"Python parse failed for {relative}: {error}"))
            else:
                findings.append(Finding("OK", f"Python parse passed: {relative}"))
        elif relative.endswith("test_event_agent.py"):
            findings.append(Finding("WARN", "regression test file is absent: outlook_event_automation/test_event_agent.py"))

    config_path = root / "outlook_event_automation/config.example.json"
    if config_path.is_file():
        try:
            json.loads(config_path.read_text(encoding="utf-8"))
            findings.append(Finding("OK", "config.example.json is valid JSON"))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(Finding("ERROR", f"config.example.json is invalid: {exc}"))

    doc_expectations = {
        "README.md": ("outlook_event_automation", "docs/index.html", "integrations/hermes.md", "systemd"),
        "outlook_event_automation/README.md": ("event_agent.py", "integrations/hermes.md", "systemd", "health-report"),
        "outlook_event_automation/integrations/hermes.md": ("/health", "cron", "维护", "密钥"),
        "docs/index.html": ("github.com/whitesweater/outlook-event-automation", "部署"),
    }
    for relative, needles in doc_expectations.items():
        path = root / relative
        if not path.is_file():
            continue
        missing = contains_all(path, needles)
        if missing:
            findings.append(Finding("WARN", f"documentation anchors missing in {relative}: {', '.join(missing)}"))
        else:
            findings.append(Finding("OK", f"documentation anchors present: {relative}"))

    inside = run_git(root, "rev-parse", "--is-inside-work-tree")
    if inside.returncode != 0:
        findings.append(Finding("ERROR", "repository root is not a readable Git worktree"))
        return findings, facts

    branch = run_git(root, "branch", "--show-current").stdout.strip() or "DETACHED"
    head = run_git(root, "rev-parse", "HEAD").stdout.strip()
    status = run_git(root, "status", "--porcelain=v1", "--untracked-files=all").stdout.splitlines()
    facts.update({"branch": branch, "head": head, "worktree_entries": len(status)})
    findings.append(Finding("OK" if not status else "WARN", f"worktree entries: {len(status)}"))

    tracked_result = run_git(root, "ls-files", "-z")
    tracked = [item for item in tracked_result.stdout.split("\0") if item]
    unsafe: list[str] = []
    for relative in tracked:
        path = Path(relative)
        if path.name.startswith(".env") and path.name != ".env.example":
            unsafe.append(relative)
        if path.name in UNSAFE_TRACKED_NAMES or path.suffix.lower() in UNSAFE_SUFFIXES:
            if path.name != ".env.example":
                unsafe.append(relative)
        if "token" in path.name.lower() and "example" not in path.name.lower():
            unsafe.append(relative)
    unsafe = sorted(set(unsafe))
    if unsafe:
        findings.append(Finding("ERROR", "runtime/secret-like files tracked: " + ", ".join(unsafe)))
    else:
        findings.append(Finding("OK", "no known runtime or secret-like filenames are tracked"))

    for relative in REQUIRED:
        if (root / relative).is_file() and relative not in tracked:
            findings.append(Finding("WARN", f"required file exists but is not tracked: {relative}"))
    test_relative = "outlook_event_automation/test_event_agent.py"
    if (root / test_relative).is_file() and test_relative not in tracked:
        findings.append(Finding("WARN", f"test file exists but is not tracked: {test_relative}"))

    remote_url = run_git(root, "remote", "get-url", "origin")
    if remote_url.returncode == 0:
        facts["origin"] = safe_remote_url(remote_url.stdout.strip())
        findings.append(Finding("OK", "origin remote is configured"))
    else:
        findings.append(Finding("WARN", "origin remote is not configured"))

    upstream = run_git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    if upstream.returncode == 0:
        upstream_name = upstream.stdout.strip()
        facts["upstream"] = upstream_name
        counts = run_git(root, "rev-list", "--left-right", "--count", f"{upstream_name}...HEAD")
        if counts.returncode == 0:
            behind, ahead = (int(part) for part in counts.stdout.split())
            facts.update({"tracking_ref_behind": behind, "tracking_ref_ahead": ahead})
            level = "OK" if behind == 0 and ahead == 0 else "WARN"
            findings.append(Finding(level, f"cached tracking ref comparison: behind={behind} ahead={ahead}"))
    else:
        findings.append(Finding("WARN", "current branch has no upstream tracking ref"))

    if check_origin:
        if branch == "DETACHED":
            findings.append(Finding("WARN", "live origin comparison skipped for detached HEAD"))
        elif remote_url.returncode != 0:
            findings.append(Finding("WARN", "live origin comparison skipped because origin is absent"))
        else:
            live = run_git(root, "ls-remote", "--heads", "origin", f"refs/heads/{branch}", timeout=30)
            if live.returncode != 0:
                findings.append(Finding("WARN", f"live origin comparison failed with exit code {live.returncode}"))
            elif not live.stdout.strip():
                findings.append(Finding("WARN", f"origin has no branch refs/heads/{branch}"))
            else:
                remote_head = live.stdout.split()[0]
                facts["live_origin_head"] = remote_head
                level = "OK" if remote_head == head else "WARN"
                relation = "matches" if level == "OK" else "differs from"
                findings.append(Finding(level, f"live origin {branch} {relation} local HEAD"))

    return findings, facts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, help="Repository root; auto-detected when omitted")
    parser.add_argument("--check-origin", action="store_true", help="Compare HEAD with the live origin branch via git ls-remote")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    args = parser.parse_args()

    root = args.repo_root.resolve() if args.repo_root else find_root(Path.cwd().resolve())
    if root is None:
        print("ERROR: could not locate repository root", file=sys.stderr)
        return 2
    findings, facts = audit(root, args.check_origin)
    if args.json:
        print(json.dumps({"facts": facts, "findings": [finding.__dict__ for finding in findings]}, indent=2, ensure_ascii=False))
    else:
        print(f"Repository: {root}")
        for key, value in facts.items():
            if key != "repo_root":
                print(f"FACT {key}={value}")
        for finding in findings:
            print(f"{finding.level}: {finding.message}")
    return 1 if any(finding.level == "ERROR" for finding in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
