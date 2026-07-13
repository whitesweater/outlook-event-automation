# 私人 Outlook 从头配置

目标：

`私人 Outlook mailbox -> 本服务读取 /me/messages -> AI 抽取活动 -> 写入日历`

这条路线不依赖学校管理员审批。不要复用学校 quickstart 创建的单租户 app。

## 1. 新建 Microsoft App Registration

进入 Microsoft Entra admin center：

`App registrations -> New registration`

填写：

- Name: `outlook-event-agent-personal`
- Supported account types:
  - 选择 `Accounts in any organizational directory and personal Microsoft accounts`
  - 中文界面通常类似：`任何组织目录中的帐户和个人 Microsoft 帐户`
- Redirect URI:
  - Platform: `Web`
  - URI: `http://localhost:5000/getAToken`

Redirect URI 只用于下面的 `auth_code + SSH tunnel` 分支。若选择 `device_code`，可以不创建 Web redirect，
但必须按第 5 节开启 public client flow。

创建后复制：

- `Application (client) ID`

## 2. 创建 Client Secret

此步骤只用于 `auth_code`。选择 `device_code` 时跳过本节，且不要为了设备码把 client secret 放进服务器。

进入：

`Certificates & secrets -> Client secrets -> New client secret`

复制 **Value**，不是 Secret ID。

注意：Value 只显示一次。

## 3. 添加 Graph Delegated Permissions

进入：

`API permissions -> Add a permission -> Microsoft Graph -> Delegated permissions`

添加：

- `Mail.Read`
- `Calendars.ReadWrite`
- `offline_access`
- `User.Read`

如果服务只查询日历、不创建、修改或删除事件，可把 `Calendars.ReadWrite` 降为 `Calendars.Read`。本项目默认
会把确认过的活动写入 Outlook Calendar，因此完整链路需要 `Calendars.ReadWrite`。

不要添加 Application permissions。私人 Outlook delegated flow 不需要学校管理员同意。

## 4. 写入服务器配置

服务器上的部署路径示例：

`/opt/outlook-event-agent`

`config.local.json` 里的 Microsoft 配置应为：

```json
"microsoft": {
  "tenant": "consumers",
  "auth_mode": "auth_code",
  "client_id": "NEW_APPLICATION_CLIENT_ID",
  "redirect_port": 5000,
  "redirect_path": "/getAToken",
  "redirect_uri": "http://localhost:5000/getAToken",
  "scopes": [
    "offline_access",
    "Mail.Read",
    "Calendars.ReadWrite",
    "User.Read"
  ]
}
```

`.env` 里写：

```bash
MICROSOFT_CLIENT_SECRET=NEW_CLIENT_SECRET_VALUE
```

## 5. 授权私人 Outlook

授权有两个互斥分支，`auth_mode` 和命令必须匹配。

### A. auth_code + SSH tunnel

本页上面的配置示例使用 `auth_code`。它需要 Web redirect URI 和 `.env` 中的
`MICROSOFT_CLIENT_SECRET`。在操作者电脑建立 SSH tunnel：

```bash
ssh -L 5000:127.0.0.1:5000 your-server
```

服务器上运行：

```bash
cd /opt/outlook-event-agent
sudo -u outlook-agent PYTHONUNBUFFERED=1 python3 event_agent.py --config config.local.json auth-microsoft-web
```

打开命令输出的 Microsoft 登录链接，选择私人 Outlook / Microsoft 账号。

### B. device_code

设备码模式不使用 SSH callback，但必须先进入 Entra App Registration：

`Authentication -> Advanced settings -> Allow public client flows -> Yes`

然后把 `config.local.json` 中的 `auth_mode` 改为 `device_code`。此分支不需要 client secret，服务器执行：

```bash
cd /opt/outlook-event-agent
sudo -u outlook-agent PYTHONUNBUFFERED=1 python3 event_agent.py --config config.local.json auth-microsoft
```

按终端显示的 device-code URL 和验证码在浏览器完成 consent。没有开启 `Allow public client flows` 时，不要
把设备码授权失败误判成邮箱或密码错误。

## 6. 测试读取

```bash
sudo -u outlook-agent python3 event_agent.py --config config.local.json run --source outlook --sink none --limit 5 --force
```

如果能看到邮件标题，私人 Outlook 读取链路就通了。

## 常见错误

### AADSTS16000 / live.com user does not exist in tenant

现象：

`User account from identity provider 'live.com' does not exist in tenant ...`

原因：

应用仍然是组织租户账号应用，不允许个人 Microsoft / Outlook.com 账号登录。

修法二选一：

- 重新创建 App Registration，并在 Supported account types 选择：
  `Accounts in any organizational directory and personal Microsoft accounts`
- 或进入现有 app 的 `Manifest`，确认：

```json
"signInAudience": "AzureADandPersonalMicrosoftAccount"
```

然后保存。还要确认 redirect URI 仍然是：

```text
http://localhost:5000/getAToken
```
