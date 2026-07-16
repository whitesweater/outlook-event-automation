# Outlook Event Automation

把活动邮件自动整理成可信日历事件的常驻服务。

这个项目适合这样的场景：活动信息散落在 Outlook 或 Gmail 邮件里，本地电脑不一定长期在线，学校或组织邮箱也不一定能拿到管理员级 Graph 权限。服务可以部署在服务器上，读取目标邮箱的新邮件，用 OpenAI-compatible Responses API 抽取活动信息，再把足够确定的事件写入 Outlook Calendar 或 Google Calendar。

项目主页：<https://whitesweater.github.io/outlook-event-automation/>

## 安装入口

支持 Ubuntu 22.04/24.04、systemd 和 Python 3.10 或更高版本。服务运行时只使用 Python 标准库；远程安装
还需要 `curl`、`tar`、CA certificates 和时区数据。

一行部署程序和 Codex 运维 skill：

```bash
curl -fsSL https://raw.githubusercontent.com/whitesweater/outlook-event-automation/main/install.sh | sudo bash
```

安装程序会保留已有配置、OAuth token、SQLite 和运行状态，但不会替你创建 OAuth 应用或完成用户 consent。
安装后按 [`AGENT_SETUP.md`](AGENT_SETUP.md) 配置、授权并验证；让 Codex 协助时可调用
`$outlook-event-automation-ops`。生产部署必须把 raw installer URL 和 `--ref` 同时固定到同一个已验证 tag
或 commit。根安装器会自动重启此前 active 的 worker/API，执行更新前需同时取得更新和重启授权。

文档地图：

- [`AGENT_SETUP.md`](AGENT_SETUP.md)：给 AI Agent 和运维者的安装、配置、验证、更新与回滚 runbook。
- [`DEVELOPMENT.md`](DEVELOPMENT.md)：开发、测试、文档同步和发布流程。
- [`outlook_event_automation/README.md`](outlook_event_automation/README.md)：CLI 与服务命令手册。
- [`outlook_event_automation/integrations/hermes.md`](outlook_event_automation/integrations/hermes.md)：Hermes 集成与排障。

## 给用户看的

你可以把它理解成一个很保守的日历助理：

- 新邮件进入目标邮箱后，服务按短间隔在线扫描读取最新邮件；服务中断后再用离线批量补处理回扫历史邮件。
- AI 提取活动标题、开始时间、结束时间、地点、组织者和摘要。
- 明确不是活动的邮件会被标记为 `ignored`。
- 多活动汇总、取消/变更/撤回通知、时间不完整或信息冲突的邮件会进入 `needs_review`；取消和变更提醒会明确提示建议删除或修改已有日程。
- 只有足够确定的事件才会写入日历，并记录为 `created`。
- 每条新事件 IM 提醒都带一段“活动说明”，交代活动主题、目的以及邮件中明确给出的主办方、嘉宾或适合人群，不再只有标题。
- 每天早上的定时推送包含两个独立章节：今日日程报告，以及过去 24 小时邮件简报；邮件简报也覆盖普通但有信息的非事件邮件。
- 用户明确确认后，微信里的 Hermes 助手可以按 `event_id` 修改标题、日期、时间、地点和提醒，或删除已取消的 Outlook 日程。
- 日历事件正文会包含 AI 摘要、来源邮件主题、发件人、收信时间、邮件链接和原始邮件正文，方便回溯。

默认提示词会尽量把事件标题、说明、地点和复核原因写成中文，同时保留机构名、项目名、房间号等不适合翻译的专有名词。

当前生产实现仍是短间隔在线扫描，不是 Microsoft Graph webhook 事件驱动。Graph subscription 可以作为下一阶段优化，但需要公网 HTTPS 回调、订阅续期和失败重放机制。

## 给开发者看的

核心流程是：

```mermaid
flowchart LR
  A["Outlook / Gmail 邮件"] --> B["前置规则过滤"]
  B --> C["Responses API 抽取"]
  C --> D{"状态判断"}
  D -->|"created"| E["Outlook / Google Calendar"]
  D -->|"ignored / needs_review / dry_run"| F["SQLite 审计与去重"]
  E --> F
```

主要实现点：

- 邮件源：Microsoft Graph 读取 Outlook，Gmail API 读取 Gmail。
- 日历端：Microsoft Graph 写 Outlook Calendar，Google Calendar API 写 Google Calendar。
- AI 抽取：使用 Responses API 的 JSON schema 输出，每封邮件返回一个结构化判断。
- 在线/离线：常驻模式推荐 `max_messages_per_poll = 1`，来一封处理一封；离线补处理用 `--limit N --batch-size 20` 回扫漏掉的邮件。
- 批处理：离线或手动回扫默认 `batch_size = 20`；模型或代理失败时会自动拆批重试。
- 守护规则：`Daily Event Alert` 和 `extraction.auto_ignore_keywords` 直接忽略；取消、撤回、多活动或缺时间强制复核。
- 去重审计：SQLite 记录 source message id、dedupe key、处理状态和远端 event id。
- 常驻运行：`serve --write` 可由 systemd 托管，适合部署在小型服务器上。
- 自动推送：通过 Hermes-compatible webhook 产出带活动说明的实时事件提醒；Hermes Cron 每天生成“今日日程 + 最近邮件简报”，并负责日报、故障告警和健康报告的 IM 投递。
- Agent 管理：提供轻量 HTTP API，方便 Hermes skill 或其他 agent 查询日程，并在用户确认后创建、修改或删除 Outlook 日程。

## 目录结构

```text
.
├── install.sh                      # Ubuntu 安装与安全更新入口
├── AGENT_SETUP.md                  # AI Agent 安装运维 runbook
├── DEVELOPMENT.md                  # 开发、测试与发布流程
├── docs/
│   └── index.html                  # GitHub Pages 项目主页
├── skills/
│   └── outlook-event-automation-ops/ # Codex 运维 skill
└── outlook_event_automation/
    ├── event_agent.py              # 核心 CLI 与服务循环
    ├── config.example.json         # 可提交的配置模板
    ├── .env.example                # 可提交的环境变量模板
    ├── deploy/
    │   ├── outlook-event-agent.service
    │   ├── outlook-event-agent-api.service
    │   ├── outlook-event-agent-digest.service
    │   └── outlook-event-agent-digest.timer
    ├── integrations/
    │   ├── hermes.md
    │   └── lightvela.md
    ├── scripts/
    │   └── install-systemd.sh
    └── data/
        └── .gitkeep                # 运行时 token / SQLite / last_run 不提交
```

## 快速开始

```bash
cd outlook_event_automation
cp config.example.json config.local.json
cp .env.example .env
```

编辑 `config.local.json`：

- `source`: `outlook` 或 `gmail`
- `calendar.sink`: `outlook`、`google` 或 `none`
- `extraction.openai_model`: Responses API 使用的模型名
- `extraction.batch_size`: 每次模型请求处理的邮件数量
- `extraction.auto_ignore_keywords`: 不进入个人日历的噪声活动关键词，例如消防演练、发电机负载测试
- `calendar.include_source_email_body`: 是否把原始邮件正文附到日历事件里

编辑 `.env`：

```text
OPENAI_API_KEY=replace-with-openai-compatible-api-key
OPENAI_BASE_URL=
OPENAI_RESPONSES_URL=
MICROSOFT_CLIENT_SECRET=replace-with-client-secret
MICROSOFT_USER_ID=replace-with-mailbox-upn
NOTIFY_WEBHOOK_URL=
NOTIFY_WEBHOOK_TOKEN=
HERMES_WEBHOOK_URL=
HERMES_WEBHOOK_FALLBACK_URL=
HERMES_WEBHOOK_SECRET=
OUTLOOK_AGENT_API_TOKEN=
```

直连 OpenAI 时保持 `OPENAI_BASE_URL` 和 `OPENAI_RESPONSES_URL` 为空；使用兼容代理时填写
以 `/v1` 结尾的 API base，或在 `OPENAI_RESPONSES_URL` 中填写完整的 `/responses` 地址。

source 和 sink 是两个独立连接。按实际组合完成授权：

| 邮件源 | 日历目标 | 必需授权 |
| --- | --- | --- |
| Outlook | Outlook | Microsoft：`Mail.Read` + `Calendars.ReadWrite` |
| Outlook | Google | Microsoft：`Mail.Read`；Google：Calendar scope |
| Gmail | Google | Google：Gmail readonly + Calendar scope |
| Gmail | Outlook | Google：Gmail readonly；Microsoft：`Calendars.ReadWrite` |
| Outlook / Gmail | `none` | 只需邮件源读取授权 |

授权 Microsoft：

```bash
python3 event_agent.py --config config.local.json auth-microsoft
```

`device_code` 要求 Entra App Registration 开启 `Allow public client flows`。如果使用 `auth_code`，需配置
Web redirect URI 与 client secret，并在无桌面服务器上通过 SSH tunnel 运行 `auth-microsoft-web`；详见
[`outlook_event_automation/docs/private-outlook-from-scratch.md`](outlook_event_automation/docs/private-outlook-from-scratch.md)。

需要 Gmail 或 Google Calendar 时授权 Google：

```bash
python3 event_agent.py --config config.local.json auth-google
```

先做一次不写日历的扫描：

```bash
python3 event_agent.py --config config.local.json run \
  --source outlook --sink none --limit 20 --force
```

确认结果后再写入日历：

```bash
python3 event_agent.py --config config.local.json run \
  --source outlook --sink outlook --limit 20 --write
```

常驻在线模式默认每轮只读最新 1 封，适合服务器长期运行：

```bash
python3 event_agent.py --config config.local.json serve --write
```

服务中断后，用离线补处理回扫最近邮件：

```bash
python3 event_agent.py --config config.local.json run \
  --source outlook --sink outlook --limit 50 --batch-size 20 --write
```

## 常驻部署

安装 systemd 服务：

```bash
sudo APP_DIR=/opt/outlook-event-agent bash scripts/install-systemd.sh
```

然后在服务器上编辑：

- `/opt/outlook-event-agent/config.local.json`
- `/opt/outlook-event-agent/.env`

启动与查看日志：

```bash
sudo systemctl start outlook-event-agent
sudo systemctl status outlook-event-agent
journalctl -u outlook-event-agent -f
```

服务默认执行：

```bash
python3 /opt/outlook-event-agent/event_agent.py \
  --config /opt/outlook-event-agent/config.local.json serve --write
```

新部署优先使用仓库根 `install.sh`，上面的 `scripts/install-systemd.sh` 主要保留给已位于
`outlook_event_automation/` 目录的现有 checkout。更新前备份 `/opt/outlook-event-agent`，使用固定 tag
执行根安装器，更新后检查 Python 语法、两个 service、日志、health 和 API；完整命令与回滚步骤见
[`AGENT_SETUP.md`](AGENT_SETUP.md)。当前根安装器直接拒绝非默认 `APP_DIR` / `--app-dir`，且会自动重启
更新前 active 的 worker/API；执行前必须已有相应重启授权。

## 自托管 Hermes 集成

这个组件不直接绑定某一个 IM 平台。当前生产路径使用自托管 Hermes：本服务主动发送 Hermes webhook，Hermes 负责转发到 `weixin`、`qqbot` 或 `feishu`，并通过 `outlook-mail-events` skill 查询、新增、修改和删除 Outlook 日程。不要修改 Hermes 源码；项目适配放在 Hermes home 的 `config.yaml`、`skills/`、`scripts/` 和 `bin/`。

推荐自托管 Hermes 架构：

```mermaid
flowchart LR
  A["邮件日历服务"] -->|"new_event / calendar_change_needs_review / daily_digest / fault / health_report"| B["Self-hosted Hermes"]
  B --> C["微信 / QQ / 飞书"]
```

开启方式：

1. 在 `config.local.json` 里设置：

```json
{
  "notifications": {
    "enabled": true,
    "provider": "webhook",
    "notify_target": "hermes-webhook",
    "hermes_webhook_url_env": "HERMES_WEBHOOK_URL",
    "hermes_webhook_fallback_url_env": "HERMES_WEBHOOK_FALLBACK_URL",
    "hermes_webhook_secret_env": "HERMES_WEBHOOK_SECRET",
    "webhook_timeout_seconds": 120,
    "webhook_max_attempts": 1,
    "webhook_retry_seconds": 300,
    "hermes_webhook_fallback_max_attempts": 1,
    "new_event_alerts": true,
    "new_event_alert_statuses": ["created", "needs_review"],
    "daily_digest_hours": 24,
    "fault_cooldown_minutes": 30,
    "health_max_notification_failure_age_minutes": 120
  }
}
```

2. 在 `.env` 里设置 Hermes route：

```text
HERMES_WEBHOOK_URL=https://your-hermes.example/webhooks/outlook-event-agent
HERMES_WEBHOOK_FALLBACK_URL=https://your-hermes.example/webhooks/outlook-event-agent-qq
HERMES_WEBHOOK_SECRET=replace-with-route-secret
```

3. 预览日报：

```bash
python3 event_agent.py --config config.local.json notify-digest --hours 24 --dry-run
```

4. 发送日报：

```bash
python3 event_agent.py --config config.local.json notify-digest --hours 24
```

5. 预览健康报告：

```bash
python3 event_agent.py --config config.local.json health-report --dry-run --always
```

6. 服务器上启用每日定时推送：

```bash
sudo systemctl enable --now outlook-event-agent-digest.timer
systemctl list-timers outlook-event-agent-digest.timer
```

webhook payload 统一包含：

- `source`: 固定为 `outlook_event_automation`
- `type`: `new_event`、`event_needs_review`、`calendar_change_needs_review`、`daily_digest`、`fault` 或 `health_report`
- `severity`: `info`、`ok` 或 `error`
- `title`: 消息标题
- `markdown`: 适合 IM 展示的 Markdown 文本
- `text`: 去掉简单 Markdown 后的纯文本
- `payload`: 结构化事件、统计或故障上下文

服务常驻运行时，如果邮件读取、AI 抽取或日历写入抛出异常，会发送 `fault` 告警；`fault_cooldown_minutes` 用来避免同一个故障刷屏。
服务从新邮件中记录出新活动时会立即发送带“活动说明”的事件级提醒：`created` 表示已经写入日历，
`needs_review` 表示发现疑似活动或取消/变更通知，需要人工判断。重复邮件、dry run 和已忽略邮件不会推送。
Hermes webhook 遇到明确的网络连接错误、408、429 或 5xx 时，会复用同一个 `X-Request-ID` 做有限重试；401/403 等非瞬时错误不会重试。读取 timeout 的投递结果未知，Hermes 可能仍在后台处理，因此不会盲目重试或误记成功，而是进入健康报告。最终失败会记录在 `data/notification_state.json`，并在 `health_max_notification_failure_age_minutes` 窗口内进入 `health-report`；历史记录仍保留在健康 payload 中供排障，但不会让小时 watchdog 永久重复报警。设为 `0` 可让失败一直保持异常，直到同类型通知成功。如果是 Hermes Cron 直接投递日报失败，请看 `hermes cron list/status` 的 `last_delivery_error`，并按 `integrations/hermes.md` 配置微信重试或 QQ fallback。

Hermes 或其他 agent 查询 API：

```bash
python3 event_agent.py --config config.local.json api-server
curl -H "Authorization: Bearer $OUTLOOK_AGENT_API_TOKEN" \
  http://127.0.0.1:8791/digest?hours=24
curl -H "Authorization: Bearer $OUTLOOK_AGENT_API_TOKEN" \
  'http://127.0.0.1:8791/agenda-range?date=today&days=7&limit=100'
curl -H "Authorization: Bearer $OUTLOOK_AGENT_API_TOKEN" \
  'http://127.0.0.1:8791/mail-digest?hours=24&limit=20'
```

API token 缺失或不匹配时，服务会拒绝所有请求，即使只监听 loopback；`confirmed: true` 只是用户意图确认，
不能代替认证。`mail-digest` 只返回经过最小化和尽力脱敏的主题、发件人与摘要，不包含原始正文或邮件 ID，
但自动脱敏不可能覆盖所有敏感信息，投递到微信/QQ 前仍应按组织的数据策略评估。

如果要让 Hermes 在用户确认后管理 Outlook 日程，需要在服务器配置中开启
`api.allow_write_actions=true`。创建、修改、删除分别调用 `POST`、`PATCH`、`DELETE /calendar-events`；
修改和删除使用 `/agenda` 返回的 `event_id`。三个写操作都要求请求体包含 `confirmed: true`，避免模型误触发。
Hermes 通过 terminal 写入包含中文的日程时，skill 必须把 payload 序列化成 ASCII-only JSON（中文使用标准 `\uXXXX`），并在调用 terminal 前确认完整命令逐字节均为 ASCII；标题、地点、描述、URL 路径和全角标点都不能残留原始 Unicode。不要用 `/approve always` 绕过 Unicode URL 安全告警。更新 skill 后仅重启 Hermes 不够：网关会恢复微信/QQ 的持久化历史，必须在受影响的实际聊天中执行 `/new`（或使用受支持的定向会话重置），再在该平台的新会话中完成真实 dry-run；另开 CLI 会话不能替代这项验证。
Microsoft delegated scopes 必须包含 `Calendars.ReadWrite`，新增 scope 后需重新授权。

更多配置见：

- `outlook_event_automation/integrations/hermes.md`: 自托管 Hermes 的 provider、webhook、skill、Cron、排障和维护手册
- `outlook_event_automation/integrations/lightvela.md`

## 状态语义

| 状态 | 含义 |
| --- | --- |
| `created` | 已创建日历事件 |
| `updated` | 用户确认后已修改 Outlook 日历事件 |
| `deleted` | 用户确认后已删除 Outlook 日历事件 |
| `dry_run` | 测试模式下的可写候选，没有真的写日历 |
| `needs_review` | 像活动，但不够确定，需要人工检查 |
| `ignored` | 明确不是要写入日历的活动 |

## 安全边界

不要提交这些文件：

- `.env`
- `config.local.json`
- `outlook_event_automation/data/*.sqlite3`
- OAuth token、扫描日志和 `last_run.json`

仓库里的 `.gitignore` 已经排除了这些运行时文件。公开提交前仍然建议跑一次 secret scan。

## GitHub Pages

项目主页在 `docs/index.html`，GitHub Pages 使用 `main` 分支的 `/docs` 目录发布。

主页内容分成两层：

- 给用户：解释它怎么把邮件变成日历事件，以及为什么有些邮件不会自动写入。
- 给开发者：解释 API、在线/离线处理、状态机、SQLite 去重、Hermes 联动和 systemd 部署方式。

主页动效使用 GSAP timeline 与 ScrollTrigger，动效承担“解释流程”的职责，而不是只做装饰。
