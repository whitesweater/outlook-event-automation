---
name: outlook-event-automation-ops
description: Operate the Outlook Event Automation mail-to-calendar repository and its server deployment safely. Use when an AI agent needs to install or deploy the project, inspect production health, maintain or update the service, compare local/GitHub/production versions, verify documentation coverage, navigate the Outlook/Gmail and Hermes integration, or prepare a handoff without exposing secrets.
---

# Outlook Event Automation Ops

Use the repository as the source of truth, keep production inspection read-only by default, and require an explicit remote target before any SSH action.

## Establish scope

1. Locate the repository root by finding `outlook_event_automation/event_agent.py`, `README.md`, and `.git`.
2. Read the applicable `AGENTS.md` files before acting.
3. Record these inputs; do not infer missing remote values:
   - local repository root;
   - explicit SSH target supplied by the caller;
   - approved remote application directory;
   - Hermes home, when Hermes is in scope;
   - requested lane: audit, first deployment, maintenance, update, or recovery.
4. If the SSH target or approved remote directory is missing, continue local/GitHub audit work and report remote verification as blocked. Do not try remembered aliases, IP addresses, or neighboring hosts.

## Choose the workflow

- For repository, GitHub, documentation, or secret-boundary checks, read [references/repository-map.md](references/repository-map.md), then run `scripts/audit_repository.py`.
- For production status or Outlook helper health, read [references/operations-runbook.md](references/operations-runbook.md), then run `scripts/production_health.py` on the explicitly named host.
- For local/GitHub/production consistency, run the repository audit with `--check-origin`, then compare `scripts/deployment_manifest.py` output between the checked-out service directory and the deployed application directory.
- For first deployment, updates, rollback, or Hermes maintenance, follow the matching section in [references/operations-runbook.md](references/operations-runbook.md). Re-read the canonical repository docs linked there before executing.

## Preserve safety boundaries

- Start read-only. Do not restart services, pull code, install units, change config, authorize OAuth, run a write scan, or invoke a calendar write endpoint unless the caller explicitly requests that state change. The root installer restarts worker/API units that were active before an update, so obtain both update and restart approval before running it on an active deployment.
- Never display, copy into chat, commit, or hash secret contents. Treat `.env`, `config.local.json`, OAuth tokens, SQLite databases, `last_run` files, logs, and Hermes credentials as production-only state.
- Keep `api.allow_write_actions=false` unless confirmed calendar mutation is explicitly required. Preserve the API's `confirmed: true` gate.
- Do not modify Hermes source for project adaptation. Keep integration changes in Hermes home-level configuration, skills, scripts, and helpers, plus this repository's `outlook_event_automation/integrations/hermes.md`.
- Use dry-run or `sink none` checks before any write path. Distinguish code deployment from OAuth/config/data migration.
- Back up production-only configuration and state before an approved update; never overwrite them from Git.

## Verify in layers

Run only the layers in scope, in this order:

1. **Static repository:** repository audit, Python compile, unit tests, documentation-link review, and secret-boundary review.
2. **GitHub:** live origin comparison with `--check-origin`; report dirty, ahead, behind, diverged, and untracked states separately.
3. **Production:** systemd state, file permissions, safe config summary, API `/health`, recent run freshness, and deployed manifest.
4. **Hermes:** helper health/agenda queries, Cron status and delivery error, then model/IM checks only when requested.
5. **Write path:** dry run first; perform a real mailbox/calendar action only with explicit authorization and appropriate credentials.

After deploying a Hermes skill change, do not treat a service restart or a new CLI chat as proof that an existing messaging conversation loaded it. Gateway sessions are persisted across restarts. Rotate each affected platform-bound conversation with `/new` (or the supported targeted session-reset flow), then run the dry-run check in that fresh platform session. Leave the user's final platform session empty after verification when practical.

Do not claim “latest” from a local tracking ref alone. Do not claim “healthy” only because a process is active; include API and recent-run evidence or state the gap.

## Keep documentation aligned

For behavior, API, deployment, or integration changes, update the matching canonical docs in the same change set:

- root `README.md` for project-wide behavior and deployment;
- `outlook_event_automation/README.md` for commands and runtime behavior;
- `outlook_event_automation/integrations/hermes.md` or `lightvela.md` for integration changes;
- `docs/index.html` for public user-visible capabilities;
- this skill when the agent workflow, file map, or operational safety procedure changes.

Prefer links to canonical files over copying long configuration examples into this skill.

## Report evidence

Return:

- scope and exact targets inspected;
- local branch/HEAD, live origin branch/HEAD, worktree state, and production provenance or manifest comparison;
- service/API/Hermes health evidence with timestamps when available;
- verification commands and results;
- documentation coverage gaps;
- changes made, simplifications, remaining risks, and explicitly unverified items.

Redact all tokens, mailbox identifiers, webhook URLs, and private host details.
