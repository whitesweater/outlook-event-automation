# Outlook Event Automation Agent 安装与运维手册

本文供 AI Agent 和人工运维者按确定步骤安装、配置、验证、更新和回滚本项目。编码规范见
[`AGENTS.md`](AGENTS.md)，开发与发布流程见 [`DEVELOPMENT.md`](DEVELOPMENT.md)。

## 目标状态

完成部署后，默认应满足：

- 应用位于 `/opt/outlook-event-agent`，由系统用户 `outlook-agent` 运行。
- `outlook-event-agent.service` 负责轮询邮件并写入日历。
- `outlook-event-agent-api.service` 仅监听 `127.0.0.1:8791`，供 Hermes 或其他本机 Agent 使用。
- `.env`、`config.local.json`、OAuth token、SQLite 数据库及运行状态只保存在目标服务器，不进入 Git。
- Codex skill 安装到调用 `sudo` 的用户的 `$CODEX_HOME/skills/outlook-event-automation-ops`；默认通常是
  `~/.codex/skills/outlook-event-automation-ops`。

安装程序不会替用户创建 Microsoft Entra 或 Google OAuth 应用，也不会代替用户完成 OAuth consent。
因此“一行安装”完成的是安全的程序部署；服务要达到可用状态，仍需配置凭据并完成相应授权。

## 安全与操作边界

Agent 执行本手册时必须遵守：

1. 先确认当前主机就是目标 Ubuntu 服务器；不得把本机检查结果当成生产状态。
2. 不读取、打印、提交或在最终报告中复述 `.env`、OAuth token、完整邮件正文和 webhook secret。
3. 安装或更新前保留现有 `config.local.json`、`.env` 和 `data/`；不得用 `rsync --delete` 覆盖状态目录。
4. 默认不向公网暴露 8791 端口。需要远程访问时使用 HTTPS 反向代理、Bearer token 和防火墙限制。
5. 不修改 Hermes 源码。本项目的 Hermes 适配只能放在 Hermes home 的 `config.yaml`、`skills/`、
   `scripts/` 和 `bin/`。
6. 卸载、删除备份、清空 SQLite 或撤销 OAuth 属于破坏性操作，必须先得到用户明确授权。
7. 只有实际执行验证并读到结果后，才能报告服务正常。
8. 根安装器会自动重启执行前处于 active 的 worker/API。更新生产环境前必须同时取得“更新代码”和
   “重启这些 active 服务”的授权。

## 支持环境与前置检查

推荐 Ubuntu 22.04 或 24.04、systemd、Python 3.10 或更高版本。运行时代码只使用 Python 标准库。
安装入口还需要 `curl`、`tar`、CA certificates 和系统时区数据。

```bash
python3 --version
systemctl --version | head -n 1
command -v curl tar python3
timedatectl status
```

缺少基础工具时：

```bash
sudo apt-get update
sudo apt-get install -y python3 curl tar ca-certificates tzdata
```

安装前确认网络可以访问 GitHub、Microsoft/Google OAuth 端点和所配置的 Responses API 端点。

## 一行安装

安装当前 `main` 分支：

```bash
curl -fsSL https://raw.githubusercontent.com/whitesweater/outlook-event-automation/main/install.sh | sudo bash
```

生产环境应优先安装经过验证的 tag 或 commit，而不是浮动的 `main`：

```bash
curl -fsSL https://raw.githubusercontent.com/whitesweater/outlook-event-automation/v1.0.0/install.sh \
  | sudo bash -s -- --ref v1.0.0
```

raw installer URL 和 `--ref` 必须指向同一个 tag 或 commit；不能用 `main/install.sh` 下载另一个 ref 的源码。

在执行写入前可以检查远程包结构和 Python 语法：

```bash
curl -fsSL https://raw.githubusercontent.com/whitesweater/outlook-event-automation/main/install.sh \
  | bash -s -- --dry-run --ref main
```

从已经审核过的本地 checkout 安装：

```bash
sudo SOURCE_DIR="$PWD" ./install.sh
```

根 `install.sh` 是规范安装入口。当前安装器会直接拒绝非默认 `APP_DIR` / `--app-dir`，因为 systemd unit
固定使用 `/opt/outlook-event-agent`；这不是受支持的自定义入口。如果不需要 Codex skill，可传
`--no-skill`。

## 配置输入

先编辑服务器本地配置。`OUTLOOK_AGENT_API_TOKEN` 应由密码管理器生成至少 32 bytes 的随机值；AI Agent
不得在命令输出或对话中生成、展示该值：

```bash
sudoedit /opt/outlook-event-agent/config.local.json
sudoedit /opt/outlook-event-agent/.env
sudo chown outlook-agent:outlook-agent \
  /opt/outlook-event-agent/config.local.json \
  /opt/outlook-event-agent/.env
sudo chmod 0600 /opt/outlook-event-agent/.env
```

不要把 token 作为命令行参数。把生成值写入 `.env` 的 `OUTLOOK_AGENT_API_TOKEN`。AI 抽取至少需要
`OPENAI_API_KEY`；使用 OpenAI-compatible 代理时还应设置 `OPENAI_BASE_URL`，或者设置完整的
`OPENAI_RESPONSES_URL`。

在 `config.local.json` 中选择邮件源 `source` 和日历目标 `calendar.sink`。授权要求如下：

| 邮件源 | 日历目标 | 必需授权 |
| --- | --- | --- |
| Outlook | Outlook | Microsoft：`Mail.Read` + `Calendars.ReadWrite` |
| Outlook | Google | Microsoft：`Mail.Read`；Google：Calendar scope |
| Gmail | Google | Google：Gmail readonly + Calendar scope |
| Gmail | Outlook | Google：Gmail readonly；Microsoft：`Calendars.ReadWrite` |
| Outlook / Gmail | `none` | 只需邮件源读取授权；适用于 dry run |

Microsoft 从零注册步骤见
[`outlook_event_automation/docs/private-outlook-from-scratch.md`](outlook_event_automation/docs/private-outlook-from-scratch.md)。
Google 模式需要先在 Google Cloud 创建 OAuth client，并把 client ID 和 client secret 写入本地配置。

## OAuth 授权

授权命令必须以服务用户执行，确保 token 的所有者和 systemd 运行用户一致。Microsoft 有两个明确分支：

- `device_code`：适合无桌面的服务器，但必须先在 Entra App Registration 的
  `Authentication -> Advanced settings` 中把 `Allow public client flows` 设为 `Yes`。
- `auth_code`：需要 Web redirect URI 和 client secret；无桌面服务器必须先建立 SSH tunnel，再运行
  `auth-microsoft-web`。完整私人 Outlook 配置见前述从零文档。

Microsoft 设备码授权适合无桌面的服务器：

```bash
sudo -u outlook-agent /usr/bin/python3 \
  /opt/outlook-event-agent/event_agent.py \
  --config /opt/outlook-event-agent/config.local.json auth-microsoft
```

Microsoft auth-code + SSH tunnel 分支：

```bash
# 操作者电脑：端口必须与 microsoft.redirect_port 一致
ssh -L 5000:127.0.0.1:5000 USER@SERVER

# 服务器：保持 tunnel 打开，在本地浏览器访问命令输出的登录 URL
sudo -u outlook-agent /usr/bin/python3 \
  /opt/outlook-event-agent/event_agent.py \
  --config /opt/outlook-event-agent/config.local.json auth-microsoft-web
```

Google OAuth 使用本地回调。无桌面服务器应先从操作者电脑建立端口转发，再在服务器执行授权，并在本地浏览器
打开命令输出的 URL：

```bash
ssh -L 8765:127.0.0.1:8765 USER@SERVER
sudo -u outlook-agent /usr/bin/python3 \
  /opt/outlook-event-agent/event_agent.py \
  --config /opt/outlook-event-agent/config.local.json auth-google
```

如果修改 Microsoft scopes，必须重新执行 Microsoft 授权。跨提供商组合必须完成表格中两边的授权。

## 首次启动与验证

先做不写日历的扫描：

```bash
sudo -u outlook-agent /usr/bin/python3 \
  /opt/outlook-event-agent/event_agent.py \
  --config /opt/outlook-event-agent/config.local.json \
  run --source outlook --sink none --limit 5 --force
```

把 `--source` 改为实际邮件源。确认抽取结果和时区正确后，才允许把 `--sink` 改为真实目标并添加
`--write`。

启动服务：

```bash
sudo systemctl start outlook-event-agent.service outlook-event-agent-api.service
systemctl is-enabled outlook-event-agent.service outlook-event-agent-api.service
systemctl is-active outlook-event-agent.service outlook-event-agent-api.service
sudo journalctl -u outlook-event-agent.service -n 100 --no-pager
sudo journalctl -u outlook-event-agent-api.service -n 100 --no-pager
```

验证 Python、健康报告和 API。API token 只应在子 shell 内加载，不得回显：

```bash
python3 -m py_compile /opt/outlook-event-agent/event_agent.py
sudo -u outlook-agent /usr/bin/python3 \
  /opt/outlook-event-agent/event_agent.py \
  --config /opt/outlook-event-agent/config.local.json \
  health-report --dry-run --always
sudo -u outlook-agent bash -c \
  'set -a; . /opt/outlook-event-agent/.env; set +a; \
   curl -fsS -H "Authorization: Bearer $OUTLOOK_AGENT_API_TOKEN" \
   http://127.0.0.1:8791/health >/dev/null'
```

成功标准：两个服务为 `active`，日志没有持续异常，健康报告不是 stale/error，API 返回 HTTP 200。
如果尚未运行过扫描，健康报告可能提示缺少 `last_run`；这不是通过状态，应先完成 dry run。

## Codex Agent 与 Hermes

一行安装默认同时安装仓库中的 Codex skill。新 Codex 会话可显式调用：

```text
$outlook-event-automation-ops 检查 Outlook Event Automation 的运行状态
```

skill 是运维入口，不包含生产 secrets，也不会绕过 OAuth 或日历写入确认。

自托管 Hermes 的 provider、webhook route、helper、skill、Cron 和 IM 排障见
[`outlook_event_automation/integrations/hermes.md`](outlook_event_automation/integrations/hermes.md)。安装模板前确认
Hermes home 和运行用户，不要假设固定用户名。日历新增、修改和删除仍要求 `api.allow_write_actions=true` 且
请求体包含 `confirmed: true`。

## 日常维护

```bash
systemctl is-active outlook-event-agent.service outlook-event-agent-api.service
sudo journalctl -u outlook-event-agent.service --since "24 hours ago" --no-pager
sudo journalctl -u outlook-event-agent-api.service --since "24 hours ago" --no-pager
systemctl list-timers outlook-event-agent-digest.timer
sudo du -sh /opt/outlook-event-agent/data
```

检查运行状态时区分：邮件轮询服务、Agent API、本项目 webhook、Hermes Cron 和最终 IM 通道。某一层健康不能
证明下游投递成功。完整 Hermes 排障按其集成手册逐层验证。

## 备份、更新与回滚

更新前创建 root-only 备份；备份包含 secrets，禁止上传或提交：

```bash
stamp="$(date +%Y%m%d%H%M%S)"
backup="/var/backups/outlook-event-agent/${stamp}.tar.gz"
active_file="/var/backups/outlook-event-agent/${stamp}.active-units"
sudo install -d -m 0700 /var/backups/outlook-event-agent
for unit in outlook-event-agent.service outlook-event-agent-api.service; do
  if systemctl is-active --quiet "$unit"; then
    printf '%s\n' "$unit"
  fi
done | sudo tee "$active_file" >/dev/null
sudo tar -C /opt -czf "$backup" outlook-event-agent
sudo chmod 0600 "$backup" "$active_file"
sudo tar -tzf "$backup" >/dev/null
```

最后一条命令必须成功，才把备份视为可恢复。用固定 tag 更新时，raw URL 与 `--ref` 必须固定到同一 ref。
安装程序会保留 `.env`、`config.local.json` 和 `data/`，并自动重启更新前已经 active 的 worker/API 服务；
因此执行下列命令前必须已经取得更新和重启授权：

```bash
curl -fsSL https://raw.githubusercontent.com/whitesweater/outlook-event-automation/v1.0.1/install.sh \
  | sudo bash -s -- --ref v1.0.1
```

更新后重新执行“首次启动与验证”中的语法、service、日志、health 和 API 检查。任何检查失败都应先停止继续
变更，再从最近备份回滚：

```bash
sudo systemctl stop outlook-event-agent.service outlook-event-agent-api.service
sudo mv /opt/outlook-event-agent "/opt/outlook-event-agent.failed.$(date +%Y%m%d%H%M%S)"
sudo tar -C /opt -xzf /var/backups/outlook-event-agent/BACKUP.tar.gz
sudo chown -R outlook-agent:outlook-agent /opt/outlook-event-agent
sudo install -m 0644 /opt/outlook-event-agent/deploy/outlook-event-agent.service \
  /etc/systemd/system/outlook-event-agent.service
sudo install -m 0644 /opt/outlook-event-agent/deploy/outlook-event-agent-api.service \
  /etc/systemd/system/outlook-event-agent-api.service
sudo install -m 0644 /opt/outlook-event-agent/deploy/outlook-event-agent-digest.service \
  /etc/systemd/system/outlook-event-agent-digest.service
sudo install -m 0644 /opt/outlook-event-agent/deploy/outlook-event-agent-digest.timer \
  /etc/systemd/system/outlook-event-agent-digest.timer
sudo systemctl daemon-reload
sudo sh -c 'while IFS= read -r unit; do
  [ -n "$unit" ] && systemctl start "$unit"
done < "$1"' sh /var/backups/outlook-event-agent/BACKUP.active-units
```

`BACKUP.active-units` 必须替换为与所选 tar 同一时间戳的记录。回滚只恢复更新前处于 active 的 unit；此前
inactive 的 worker/API 必须保持 inactive。回滚后也必须重新验证，不能只凭进程启动成功宣告恢复。

## 故障定位顺序

1. `python3 -m py_compile`：排除部署文件损坏或 Python 版本不兼容。
2. `systemctl status` 与 `journalctl`：确认 worker/API 是否反复重启。
3. `health-report --dry-run --always`：检查 last run、抽取失败和 webhook 状态。
4. 邮件读取失败：检查对应 OAuth token、scope、系统时间和网络。
5. AI 抽取失败：检查 key、`OPENAI_BASE_URL`/`OPENAI_RESPONSES_URL`、模型名和代理响应。
6. 日历写入失败：检查 sink 对应授权、`Calendars.ReadWrite` 或 Google Calendar scope。
7. API 失败：检查仅本机监听、Bearer token 是否一致，以及 API service 日志。
8. IM 未收到：分别验证本项目 webhook、Hermes gateway、Cron 状态和最终通道限流。

Agent 最终报告至少包含：目标主机、安装 ref、配置的 source/sink（不含 secrets）、服务 active 状态、最后一次
health 结果、实际执行的验证，以及尚未验证的外部通道。

## 卸载边界

本项目没有自动删除数据的一行命令。需要卸载时先备份，然后在用户明确确认后依次禁用 service/timer、删除
`/etc/systemd/system/outlook-event-agent*.service` 与 timer、执行 `systemctl daemon-reload`，最后再决定是否删除
`/opt/outlook-event-agent` 和系统用户。撤销 Microsoft/Google OAuth consent 与删除服务器文件是两项独立操作。
