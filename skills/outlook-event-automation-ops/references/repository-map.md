# Repository authority map

Use this map to choose the canonical source instead of duplicating instructions.

| Concern | Canonical file | What to verify |
| --- | --- | --- |
| Project overview, architecture, quick start, deployment, safety | `README.md` | Capabilities, directory map, supported status semantics, Pages source |
| Runtime CLI and operator commands | `outlook_event_automation/README.md` | Auth, dry run/write run, serve, API, digest, systemd |
| Executable behavior | `outlook_event_automation/event_agent.py` | CLI, providers, extraction rules, SQLite audit, notifications, API |
| Regression coverage | `outlook_event_automation/test_event_agent.py` | Tests match behavior changed |
| Safe configuration surface | `outlook_event_automation/config.example.json` and `.env.example` | Placeholders only; no credentials |
| systemd installation | `outlook_event_automation/scripts/install-systemd.sh` | Preserves local config/state and installs current units |
| systemd runtime | `outlook_event_automation/deploy/*` | Paths, user, commands, restart behavior, timers |
| Self-hosted Hermes | `outlook_event_automation/integrations/hermes.md` | Webhook, helper, skill, Cron, troubleshooting, upgrades |
| Managed Hermes alternative | `outlook_event_automation/integrations/lightvela.md` | Public API exposure boundaries |
| Microsoft account bootstrap | `outlook_event_automation/docs/private-outlook-from-scratch.md` | Account type, scopes, OAuth flow |
| Optional calendar sync | `outlook_event_automation/docs/sync-options.md` | Non-core sync decisions |
| Public project story | `docs/index.html` | User-visible features and deployment explanation |
| AI operational workflow | `skills/outlook-event-automation-ops/` | Safe audit, deploy, update, and handoff procedure |

## Runtime-only data

Never expect these to be in Git and never copy them into a report:

- `.env` and `config.local.json`;
- OAuth token JSON;
- `data/*.sqlite3`, `last_run` and notification state;
- logs, backups, copied messages, and credentials;
- Hermes home `.env`, provider keys, webhook secrets, and API tokens.

Use filenames, ownership, modes, timestamps, counts, and redacted health fields as evidence. Do not print contents.

## Documentation coverage rule

Apply the narrowest complete update set:

- code behavior or API: service README + root README; add/update tests;
- deployment or service units: both READMEs + matching integration guide;
- Hermes helper, webhook, skill, Cron, or upgrade: `integrations/hermes.md` + templates; update broader docs when user-visible;
- public capability: `docs/index.html` + root README;
- AI operation/install flow: this skill + whichever canonical deployment docs changed.

Run `scripts/audit_repository.py --repo-root <root> --check-origin` after documentation work. Treat its checks as a baseline, then review semantic accuracy manually.
