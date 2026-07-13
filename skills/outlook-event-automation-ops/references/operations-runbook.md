# Operations runbook

## Contents

1. [Preflight](#preflight)
2. [Install the AI skill](#install-the-ai-skill)
3. [Audit repository and GitHub](#audit-repository-and-github)
4. [First server deployment](#first-server-deployment)
5. [Read-only production health](#read-only-production-health)
6. [Compare production with source](#compare-production-with-source)
7. [Approved project update](#approved-project-update)
8. [Hermes maintenance](#hermes-maintenance)
9. [Recovery and rollback](#recovery-and-rollback)

## Preflight

Set values only from the caller or verified current context:

```bash
REPO_ROOT=/absolute/path/to/repository
TARGET=explicit-ssh-target
APP_DIR=/approved/remote/application/path
HERMES_HOME=/approved/remote/hermes/home
SKILL_DIR="$REPO_ROOT/skills/outlook-event-automation-ops"
```

Read root `AGENTS.md`, then the narrower file for every subtree changed. Keep remote work inside `APP_DIR` and `HERMES_HOME`. If `TARGET` or either approved path is absent, do not guess it.

## Install the AI skill

From an existing repository clone, expose the bundled skill to Codex with a guarded symlink. Refuse to replace a real directory so an existing installation is never nested or overwritten accidentally:

```bash
skill_target="${CODEX_HOME:-$HOME/.codex}/skills/outlook-event-automation-ops"
if [ -e "$skill_target" ] && [ ! -L "$skill_target" ]; then
  echo "Refusing to replace existing skill directory: $skill_target" >&2
  exit 1
fi
mkdir -p "$(dirname "$skill_target")"
ln -sfn "$PWD/skills/outlook-event-automation-ops" "$skill_target"
```

Run it from the repository root. A caller may instead use the product's supported skill installer against the repository subdirectory. Do not copy runtime secrets into the skill.

## Audit repository and GitHub

```bash
python3 "$SKILL_DIR/scripts/audit_repository.py" \
  --repo-root "$REPO_ROOT" --check-origin
```

The live origin check uses `git ls-remote` and does not update local refs. Interpret states precisely:

- clean and equal: checked-out commit matches the live branch;
- dirty: uncommitted local content exists even if HEAD matches;
- ahead/behind/diverged: use the reported counts only after an explicit fetch, or compare live hashes without guessing direction;
- untracked operational files: not present on GitHub until intentionally added and committed.

Before publishing, run the repository's tests and a secret scanner available in the environment. Never solve a secret finding by printing the secret.

## First server deployment

Read root `README.md`, service `README.md`, `config.example.json`, `.env.example`, `scripts/install-systemd.sh`, and relevant integration docs before acting.

Deployment is state-changing. Require an explicit target, application directory, and request to deploy. Then:

1. Verify the source commit and clean/dirty state.
2. Transfer or clone only repository content into an approved staging location.
3. Prefer the audited root `install.sh`; for an existing checkout, run
   `sudo SOURCE_DIR="$REPO_ROOT" "$REPO_ROOT/install.sh"`. Inspect installer changes before use.
4. Create server-local config from examples. Enter credentials out of band; set restrictive permissions.
5. Complete the chosen Microsoft or Google authorization flow as the service user.
6. Run a non-writing scan with `--sink none`.
7. Enable/start the worker and optional API only after the dry run succeeds.
8. Configure Hermes using `integrations/hermes.md`; do not modify Hermes source.
9. Record source commit, deployment time, config schema version or hash (never secret file hash/content), and verification results.

The root installer stages a replacement application tree and carries forward only `.env`,
`config.local.json`, and `data/`; the lower-level systemd installer copies a fixed whitelist and never
deletes runtime state. Both intentionally support only `/opt/outlook-event-agent` and `outlook-agent`
because the bundled units hard-code that contract. Treat any path-layout change as a unit and installer
code change, not as an environment override.

## Read-only production health

Run the bundled checker over SSH without installing it remotely:

```bash
ssh "$TARGET" "python3 - --app-dir /opt/outlook-event-agent --mode production" \
  < "$SKILL_DIR/scripts/production_health.py"
```

To authenticate `/health` by safely reading the server-local `.env`, run under the service account and opt in explicitly:

```bash
ssh "$TARGET" "sudo -u outlook-agent python3 - --app-dir /opt/outlook-event-agent --mode production --token-from-env-file" \
  < "$SKILL_DIR/scripts/production_health.py"
```

This checker does not restart services or print secrets. It reports unit state, safe config fields, permissions, API status, and selected file hashes. Follow with targeted commands when needed:

```bash
ssh "$TARGET" "systemctl is-active outlook-event-agent.service outlook-event-agent-api.service"
ssh "$TARGET" "systemctl list-timers outlook-event-agent-digest.timer --no-pager"
```

Read journals only when diagnosis requires them; redact message content, addresses, URLs, IDs, and tokens from the report.

## Compare production with source

Compare deterministic manifests without copying deployed files back:

```bash
python3 "$SKILL_DIR/scripts/deployment_manifest.py" \
  --root "$REPO_ROOT/outlook_event_automation" > /tmp/outlook-local.manifest
ssh "$TARGET" "python3 - --root /opt/outlook-event-agent" \
  < "$SKILL_DIR/scripts/deployment_manifest.py" > /tmp/outlook-production.manifest
diff -u /tmp/outlook-local.manifest /tmp/outlook-production.manifest
rm -f /tmp/outlook-local.manifest /tmp/outlook-production.manifest
```

The manifest includes only versioned operational code, templates, docs, and unit definitions. It excludes `.env`, local config, tokens, databases, logs, and other runtime state. A clean diff proves file equality for the manifest scope, not configuration or data equality.

## Approved project update

Do not combine update approval with restart approval unless the caller clearly requested both. The root
installer automatically restarts worker/API units that were active before an update; do not run it on an
active deployment until both actions are approved.

1. Audit and test the intended source commit locally.
2. Back up `.env`, `config.local.json`, `data/`, and relevant Hermes home adaptations on the server with restrictive access.
3. Capture pre-update unit/API health and manifests.
4. Stage the new source and review the installer diff, config schema changes, OAuth scope changes, unit changes, and migrations.
5. Deploy the approved revision while preserving runtime-only state.
6. Run static checks and a non-writing scan before restart where practical.
7. Restart only affected approved units; verify active state, API health, recent processing, helper queries, Cron state, and notification delivery as applicable.
8. Compare production manifest to the intended commit and retain rollback metadata.

Use Lore-style commits when committing repository changes. Update all matching docs in the same change set.

## Hermes maintenance

Treat `outlook_event_automation/integrations/hermes.md` as canonical. In particular:

- keep project adaptation under Hermes home, not Hermes source;
- use the named provider and environment-backed keys documented there;
- inspect `hermes cron list/status` for direct Cron delivery failures;
- validate helper `health`, `agenda`, `agenda-range`, and dry-run calendar actions in scope;
- after changing a Hermes skill, rotate each affected messaging conversation with `/new` or the supported targeted session-reset flow, then run a real dry-run in that fresh platform session; restarting the gateway preserves its platform session history, and a separate CLI session does not prove that Weixin/QQ loaded the new skill;
- use Hermes' supported update command and backup mechanism for an approved Hermes upgrade;
- re-check gateway/dashboard units, targets, Cron, helper, model connectivity, and IM delivery after an upgrade.

Never reuse a historical compatibility patch without confirming the installed Hermes version and current upstream code.

## Recovery and rollback

Prefer rollback to the recorded previously healthy source plus preserved runtime state. Do not delete databases, tokens, or config to “start clean.”

1. Capture current failure evidence before changing state.
2. Identify whether the fault is code, config, credentials/scopes, upstream API, service manager, Hermes model, Cron, or IM delivery.
3. Restore only the failed layer from a known backup or commit.
4. Re-run the same layered verification used before the update.
5. Report what remains unverified; do not declare recovery from `systemctl is-active` alone.
