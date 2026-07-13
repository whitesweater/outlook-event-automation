# Development Guide

本文说明 Outlook Event Automation 的本地开发、验证、文档同步和发布流程。生产安装与运维见
[`AGENT_SETUP.md`](AGENT_SETUP.md)。仓库级行为约束和 Lore commit 格式见 [`AGENTS.md`](AGENTS.md)。

## 技术边界

- 运行时核心是 `outlook_event_automation/event_agent.py`，只使用 Python 标准库。
- 支持 Python 3.10 或更高版本；推荐在 Ubuntu 22.04/24.04 和当前受支持的 Python 版本上验证。
- 不添加第三方依赖，除非需求明确要求并经过审查。
- `.env`、`config.local.json`、OAuth token、SQLite、last-run、notification state 和日志不得提交。
- Hermes 适配放在本仓库模板及 Hermes home，不修改 Hermes upstream 源码。

## 本地准备

```bash
git clone https://github.com/whitesweater/outlook-event-automation.git
cd outlook-event-automation/outlook_event_automation
cp config.example.json config.local.json
cp .env.example .env
chmod 0600 .env
```

只在本地 ignored 文件中填入测试凭据。优先使用专用测试邮箱、测试日历和低权限 OAuth 应用，不要复制生产
token。跨提供商 source/sink 组合需要分别授权，矩阵见 [`AGENT_SETUP.md`](AGENT_SETUP.md)。

## 代码地图

- `outlook_event_automation/event_agent.py`：CLI、邮件客户端、AI 抽取、日历写入、SQLite、通知和 HTTP API。
- `outlook_event_automation/test_event_agent.py`：标准库 `unittest` 回归测试。
- `outlook_event_automation/config.example.json`、`.env.example`：可提交配置契约。
- `outlook_event_automation/deploy/`：systemd units。
- `outlook_event_automation/integrations/hermes_templates/`：Hermes helper、skill 和 Cron 脚本模板。
- `outlook_event_automation/integrations/`：集成与运维手册。
- `install.sh`：远程或本地 checkout 的规范安装入口。
- `skills/outlook-event-automation-ops/`：安装到 Codex home 的运维 skill。
- `docs/index.html`：GitHub Pages 项目主页。

## 开发循环

先用测试锁定已有行为，再做小而可回滚的修改。优先复用现有函数和配置结构，不为单一调用引入新抽象。

从仓库根运行基础验证：

```bash
python3 -m py_compile outlook_event_automation/event_agent.py
cd outlook_event_automation
python3 -m unittest -v test_event_agent.py
```

验证示例邮件的完整抽取路径需要 Responses API key，但不应写入真实日历：

```bash
python3 event_agent.py --config config.local.json run \
  --source fixture \
  --fixture fixtures/sample_event_email.json \
  --sink none --limit 10 --force
```

安装器改动至少验证帮助、dry run 和 shell 语法：

```bash
bash -n install.sh
./install.sh --help
SOURCE_DIR="$PWD" ./install.sh --dry-run
```

不要在开发机上为了测试安装器而启动或覆盖生产 service。systemd 集成测试必须使用明确的临时服务器，并在
报告中写清目标主机。

## 测试要求

行为变更应覆盖最接近边界的测试：

- 邮件解析/抽取：非事件、缺失时间、多活动、取消、撤回和变更通知。
- 日历写操作：scope、`confirmed=true`、dry run、时间窗口和审计状态。
- API：认证、loopback 默认值、输入错误和写入开关。
- 通知与摘要：敏感字段不会进入 IM payload，失败不会被伪装成成功。
- 安装/更新：保留 `.env`、config、OAuth token、SQLite 和 notification state。

有真实凭据时再做 Microsoft/Google/Hermes 集成验证。没有凭据时必须明确写 `Not-tested`，不能用 mock/unit
结果代替真实外部服务状态。

提交前至少执行：

```bash
git diff --check
python3 -m py_compile outlook_event_automation/event_agent.py
(cd outlook_event_automation && python3 -m unittest -v test_event_agent.py)
bash -n install.sh
```

## 文档同步矩阵

同一 change set 内更新匹配文档：

| 变更 | 必须检查或更新 |
| --- | --- |
| 用户能力、状态语义、整体架构 | 根 `README.md`、`outlook_event_automation/README.md`、`docs/index.html` |
| CLI、配置键、环境变量 | 两个 README、example config/env、`AGENT_SETUP.md` |
| HTTP API 或日历写入 | 两个 README、`integrations/hermes.md`、Hermes helper/skill 模板 |
| Hermes webhook、Cron、IM 投递 | `integrations/hermes.md`、相关模板、需要时更新 Pages |
| 安装、systemd、更新或回滚 | `install.sh`、units、`AGENT_SETUP.md`、两份 README |
| Codex 运维流程 | `skills/outlook-event-automation-ops/`、`AGENT_SETUP.md`、根 `AGENTS.md` 指针 |

README 是导航和常用操作入口；`AGENT_SETUP.md` 是规范部署 runbook；`integrations/hermes.md` 是 Hermes
细节的单一事实来源。避免把完整 Hermes 配置复制到多个文件。

## Secret 与公开提交检查

```bash
git status --short --ignored
git diff --check
git ls-files
```

重点确认没有跟踪 `.env`、`config.local.json`、`data/*`、token、数据库、日志、备份和生产专用配置。示例中只
能使用明显的 placeholder。发现疑似 secret 时先停止发布并轮换凭据；从最新 commit 删除文本不能撤销已经
泄露的 secret。

## Commit 与发布

提交信息遵守仓库 Lore protocol：首行说明为什么修改，并用 `Constraint:`、`Tested:`、`Not-tested:` 等 trailer
保留约束和验证证据。不要把无关工作区修改混入同一提交。

建议发布流程：

1. 确认工作树只包含本次范围，所有逻辑、测试、模板和文档都已跟踪。
2. 执行完整的提交前验证，并检查 GitHub Pages 与 README 能描述当前行为。
3. 从干净 checkout 运行 `SOURCE_DIR="$PWD" ./install.sh --dry-run`。
4. 创建遵循语义版本的 annotated tag，例如 `v1.0.0`。
5. 推送 commit 与 tag，确认 GitHub 的 tag archive 可被根 `install.sh --ref TAG` 下载。
6. 在干净 Ubuntu 上按 [`AGENT_SETUP.md`](AGENT_SETUP.md) 安装该 tag，完成 service、health 和 API 验证。
7. 如果发布包含 Hermes 变更，再验证 helper、skill、日报、watchdog 和至少一个实际 IM 通道。

生产更新必须固定 tag 或 commit，并在更新前备份。不要把尚未提交的本地 checkout 或浮动 `main` 描述成可
复现 release。
