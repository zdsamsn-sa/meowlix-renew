# 🚀 Meowlix FreeGP 自动续期脚本 (GitHub Actions)

自动登录并完成 [Meowlix FreeGP](https://freegp.meowlix.cc) 面板的服务器续期任务。针对 GitHub Actions 数据中心 IP 难以通过 Cloudflare Turnstile 的问题，本项目采用 **Cookie 会话注入 + Patchright 持久化上下文 + 自动刷新 Secret + Telegram 截图通知** 的稳定方案。

---

## ✨ 功能特性

- **🍪 Cookie 免登录（绕过 Turnstile）**：优先注入 `SGSESSION` Cookie 直接进入面板，不再受机房 IP 过盾失败困扰。
- **🔄 Cookie 自动刷新回写**：每次运行后自动保存 `state.json` 并提取最新 Cookie 到 `new_cookie.txt`，通过 `GH_PAT` 自动更新仓库 Secret `COOKIE_VALUE`。
- **⏳ 冷却期精准识别**：自动识别 `7d 1h Renew now` 等未到续期窗口的倒计时文案，视为正常跳过（退出码 `0`），不报错、不误点。
- **🎯 续期结果双重校验**：精确匹配可用的 `Renew` 按钮，处理确认弹窗 / `Add N days`，并通过成功文案与按钮重新冷却状态双重验证。
- **📸 Telegram 图文通知**：关键节点（冷却中、续期成功、Cookie 失效、脚本异常）自动截图并上传至 Telegram（`sendPhoto`）。
- **🧹 自动清理旧记录**：Workflow 每次执行后自动删除历史运行，仅保留最近 **5 次** 运行记录与产物用于对比。
- **🖥️ 虚拟显示与依赖修复**：内置常驻 `Xvfb` 显示服务；自动清理失效的微软 APT 源（避免 `403 Forbidden`）。

---

## 📂 项目结构

```text
.
├── app.py                          # 自动续期主脚本
├── requirements.txt                # Python 依赖
├── .github/
│   └── workflows/
│       └── renew.yml               # GitHub Actions 工作流
└── README.md

##🔑 配置 Secrets
进入 GitHub 仓库的 Settings → Secrets and variables → Actions，添加以下 Secrets：

Secret 名称	是否必填	说明
SERVER_ID	✅	服务器 ID，例如 1161ba23（对应 https://freegp.meowlix.cc/server/<SERVER_ID>/overview）
COOKIE_NAME	✅	面板会话 Cookie 名称，默认 SGSESSION（可在浏览器 DevTools 中确认）
COOKIE_VALUE	✅	面板会话 Cookie 值（首次需手动从浏览器获取，后续自动刷新）
GH_PAT	⭐ 推荐	GitHub Personal Access Token，用于自动回写更新 COOKIE_VALUE（需 Secrets: Read and write 权限）
TG_BOT_TOKEN	⭐ 可选	Telegram Bot Token（用于推送图文通知）
TG_CHAT_ID	⭐ 可选	Telegram Chat ID（用户或群组 ID）
NODE_LINK	⭐ 可选	代理节点链接；未配置或启动失败时自动直连
🛠️ 首次使用指南
1. 获取初始 Cookie (COOKIE_VALUE)
在自己电脑的 Chrome/Edge 浏览器中打开 https://freegp.meowlix.cc/auth/login 并手动登录。

按 F12 打开开发者工具 → 切换到 Application (应用) → Cookies → https://freegp.meowlix.cc。

找到会话 Cookie（通常为 SGSESSION 或含 session 的项），复制其 Name 和 Value。

将 Name 填入 COOKIE_NAME，Value 填入 COOKIE_VALUE。

2. 配置自动刷新权限 (GH_PAT)
若希望每次跑完自动延长 Cookie 寿命，避免频繁手动替换：

打开 GitHub Settings → Developer settings → Personal access tokens。

Fine-grained token：仅授权目标仓库，权限勾选 Secrets: Read and write 与 Contents: Read。

或 Classic token：勾选 repo。

将生成的 Token 存入仓库 Secret GH_PAT。

3. 配置 Telegram 截图通知（可选）
在 Telegram 中通过 @BotFather 创建 Bot，获取 TG_BOT_TOKEN。

向 Bot 发送任意消息后，访问 https://api.telegram.org/bot<TOKEN>/getUpdates 获取 chat.id，填入 TG_CHAT_ID。

4. 运行工作流
默认每天 UTC 10:00（北京时间 18:00）自动运行。

可在仓库 Actions → Meowlix FreeGP Renew → Run workflow 手动触发测试。

⚙️ 工作流执行流程
清理微软源 & 安装依赖：移除预装的 packages.microsoft.com 源防止 apt-get update 报 403；安装 Xvfb、patchright 及 Chromium 内核。

启动虚拟显示：后台启动 Xvfb :99 -screen 0 1920x1080x24 并写入 DISPLAY=:99。

代理检测：若配置 NODE_LINK 且本地 1081 端口监听成功则启用代理，否则直连。

运行续期 (app.py)：

恢复 state.json 并注入环境变量 COOKIE_VALUE。

访问 /api/client 严格校验 Cookie 有效性。

进入概览页检测 Renew 按钮：

若文案含倒计时（如 7d 1h Renew now）或禁用 → 判定为冷却期，截图推送 TG，正常退出 exit 0。

若按钮可用 → 点击并处理确认弹窗 / Add N days，校验成功状态。

finally 阶段保存 state.json 并提取最新 Cookie 至 new_cookie.txt。

自动更新 Secret：读取 new_cookie.txt，调用 gh secret set COOKIE_VALUE 回写最新会话。

上传产物：上传所有 *.png 截图和 state.json。

清理旧运行：调用 gh run delete 删除第 6 次及更早的历史运行记录，仅保留最近 5 次。

📌 面板续期规则与状态说明
续期窗口：FreeGP 免费服务器生命周期通常为 7 天，到期前约 3 天开放 Renew 按钮。未开放时按钮显示倒计时（如 7d 1h Renew now），脚本会直接判定为未到时间并正常结束。

结果判定：

成功：页面出现 renewed / extended / 续期成功 等提示，或按钮重新变为冷却倒计时/禁用状态。

待确认：点击后未检测到明确文案变化，会推送截图提醒手动核查。

🩺 常见问题排查
现象	可能原因	解决方法
日志提示 Cookie 无效：被重定向到登录页	Cookie 过期或名称错误	重新在浏览器登录获取最新 COOKIE_NAME / COOKIE_VALUE 更新 Secret
自动更新 Cookie Secret 提示未配置 GH_PAT	未设置 PAT 或权限不足	按上文配置具有 Secrets 写权限的 GH_PAT
apt-get update 报 403 Forbidden	微软源失效	工作流已内置自动删除 /etc/apt/sources.list.d/ 中含 packages.microsoft.com 的文件
TG 未收到截图	未配置 TG_BOT_TOKEN/TG_CHAT_ID 或 Bot 未启动会话	确认 Token/Chat ID 正确，且先向 Bot 发送过 /start
续期点击后无反应	尚未进入窗口或接口冷却中	查看 TG 截图与冷却倒计时，等待进入窗口后再执行
🔒 安全说明
COOKIE_VALUE 与 GH_PAT 等同于账户与仓库写权限凭证，务必仅保存在 GitHub Secrets 中，切勿硬编码或提交至代码仓库。

工作流日志已对 Cookie 值做脱敏/长度输出，不会明文打印完整 Token。

text

---

### 📦 快速创建本地文件并上传

你也可以在本地建一个空目录，依次创建上述 4 个文件，然后执行：

```bash
git init
git add .
git commit -m "init meowlix freegp auto renew"
git branch -M main
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git push -u origin main
首次推送后进入仓库 Settings → Secrets and variables → Actions 填好 SERVER_ID、COOKIE_NAME、COOKIE_VALUE 即可手动触发测试。
