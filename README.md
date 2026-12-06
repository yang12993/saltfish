# Saltfish — 本地 Antigravity Agent + Chrome 闲鱼智能监控

吸收 [`Usagi-org/ai-goofish-monitor`](https://github.com/Usagi-org/ai-goofish-monitor) 的核心监控架构，结合 **本机真实 Chrome（原生 CDP） + SQLite 缓存与去重 + Antigravity 本地多模态图文审阅 + Windows 原生桌面弹窗**，**无需任何外部 LLM API Key**。

---

## 核心特性

1. **无需占用你的个人闲鱼主号**：
   - 支持导入小号 Cookie JSON 到 `data/accounts/*.json`（**直接兼容 `ai-goofish-monitor` Chrome 扩展导出的 `xianyu_state.json`**），每次在临时隔离浏览器配置中注入运行，支持多账号轮换与故障切换。
   - 也支持 `--guest` 匿名访客模式尝试；若闲鱼服务端下发登录墙或滑块验证会立即停止并提醒，绝不做绕过操作。
2. **闲鱼搜索页原生筛选 + 多页翻页**：
   - 支持配置 `personal_only`（个人闲置）、`free_shipping`（包邮）、`new_publish_option`（最新 / 1天内 / 3天内）、`region`（省/市/区三级筛选）、页面价格区间与 `max_pages`。
3. **市场行情统计与定位**：
   - 自动记录每次扫描的商品价格快照，对比当前页与近 30 天历史中位数 / P25，在审阅报告中直接标注「明显低价/疑似捡漏」或「高于中位数」。
4. **卖家完整画像 + 30 分钟 TTL 缓存**：
   - 自动采集卖家主页的在售/已售商品抽样、买卖双方好评率、信用等级与近期评价内容，帮助 Antigravity 识别“个人一手”还是“职业贩子”，并缓存于 SQLite 减少重复请求。
5. **精准关键词边界引擎 + 黑名单 + 熔断保护 (`FailureGuard`)**：
   - 纯英数字关键词按完整词边界匹配（避免 `M4` 误命中 `M40`、`Q1` 误命中 `Q1R5`）；支持 `decision_mode: "ai" | "keyword"`。
   - 支持卖家/商品黑名单自动屏蔽，以及连续失败 2 次自动暂停 2 小时的熔断保护（更新小号 Cookie 后自动重置）。

---

## 快速上手

### 1. 准备会话（任选其一，推荐小号 Cookie）
- **方式 A（推荐，不碰自己主号）**：用小号在浏览器登录闲鱼后，通过 Chrome 扩展导出状态 JSON，导入账号池：
  ```powershell
  d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish account import .\alt_state.json --name alt1
  ```
- **方式 B（独立专用 Chrome 扫码）**：
  ```powershell
  d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish login
  ```
- **方式 C（纯访客试跑）**：运行 `scan --guest`（注意：实测目前闲鱼网页版对未登录搜索接口多返回 `FAIL_SYS_SESSION_EXPIRED`，因此长期稳定监控仍建议准备一个小号 Cookie）。

### 2. 配置选品需求 (`watchlist.yaml`)
首次使用请先从示例模板复制生成本地清单（`watchlist.yaml` 已加入 `.gitignore`，个人监控规则不会随仓库提交）：
```powershell
Copy-Item watchlist.example.yaml watchlist.yaml   # Linux/macOS: cp watchlist.example.yaml watchlist.yaml
```
随后直接编辑 `watchlist.yaml`、在 Web 管理端（`/admin/tasks`）可视化修改，或直接对 Antigravity 说：
> “帮我在 watchlist 里加一个 3500 以内的索尼 A6400 个人一手监控，只要个人闲置、排除维修机。”

### 3. 绑定企业微信通知（可选，不在电脑旁时手机实时收提醒）
在企业微信建一个只有你自己的群 → 添加「群机器人」→ 复制 Webhook 地址后执行：
```powershell
d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish wecom bind --url "<你的Webhook地址>" --test
```
> 提示：如果在微信中开启企业微信的「微信插件」功能，无需额外打开企业微信 App，个人微信就能直接收到推送卡片，点击「手机端直达」可直接唤起闲鱼 App。

### 4. 手动触发或开启定时自动巡检
- **手动触发**：直接告诉 Antigravity “帮我刷一次闲鱼”，或先手动运行采集检查输出：
  ```powershell
  d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish scan
  ```
- **定时巡检**：已为你预置定时自动化 **`Saltfish 闲鱼好物定时监控`**（每天 08:00–23:30 每 30 分钟运行一次），在 Automations 面板启用即可。

### 5. 启动本地 Web 用户端与管理端（支持手机局域网同屏查看）
```powershell
d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish web --host 0.0.0.0 --port 8765
```
- 首次访问 `http://127.0.0.1:8765` 时会引导设置本地访问密码（之后电脑与同一 WiFi 下的手机浏览器共用此密码，30 天免重复登录）；如需在终端重置密码，可执行 `python -m saltfish web set-password`。
- **用户使用端 (`/deals`)**：实拍大图轮播与放大、AI 审阅结论、按需展开一键复制询问/砍价话术、个人跟进状态流转（待联系/已私聊/砍价中/已拍下/已失效/不合适）、备忘与一键拉黑；电脑端支持闲鱼扫码直达，手机浏览器支持一键唤起闲鱼 App。
- **管理端 (`/admin/*`)**：可视化编辑 `watchlist.yaml` 监控任务、管理小号 Cookie 与检测登录态、维护黑名单与重置 `FailureGuard` 熔断、一键触发手动扫描并实时看 SSE 日志、配置企微机器人与话术推送模式。

### 6. Docker 一键部署（参考 `ai-goofish-monitor`，推荐后台常驻）
镜像内置 Vue 3 前端产物、FastAPI 后端与无头 Chromium，直接挂载 `./data`、`./config.yaml` 和 `./watchlist.yaml`，与本机 Antigravity 定时自动化无缝共享同一份数据库与配置：
```powershell
# Windows（需先启动 Docker Desktop）
.\deploy-docker.ps1

# 或直接使用 Docker Compose（可用 SALTFISH_PORT=9000 自定义宿主机端口）
docker compose up -d --build
```
- Linux / macOS 可执行 `./deploy-docker.sh`。
- 在 Docker 容器内同样可直接在管理端一键触发无头扫描、检测登录态或单品在售状态；如需重新扫码获取新 Cookie，可通过管理端导入小号 JSON 或 Cookie 请求头完成热更新。

---

## CLI 命令速查

| 命令 | 用途 |
| :--- | :--- |
| `web [--host 0.0.0.0] [--port 8765]` | 启动本地 Web 用户端与管理端单端口服务（`web set-password` 可改密） |
| `account import <json> [--name <id>]` | 导入小号状态 JSON（兼容 `ai-goofish-monitor` 扩展） |
| `account import-header --header "..."` | 直接导入浏览器复制的 Cookie 请求头字符串 |
| `account list` / `account remove <id>` | 查看或删除账号池中的状态文件 |
| `wecom bind --url "..." [--test]` | 绑定企业微信群机器人 Webhook（保存在 gitignore 的 `data/secrets.json`） |
| `wecom status` / `wecom test` / `wecom unbind` | 查看、测试或解绑企业微信推送 |
| `login` / `check-login` | 打开专用 Chrome 扫码登录或检测登录态 |
| `scan [--task <id>] [--guest] [--dry-run]` | 执行扫描、行情记录、详情与卖家画像抓取 |
| `mark --item-id <id> --decision <approved\|rejected> --reason "..."` | 记录 Agent 审阅结论 |
| `notify --title "..." --message "..." --url "..."` | 同时发送 Windows 桌面弹窗 + 企业微信并写入 `recommended.md` |
| `blacklist add/list/remove` | 管理卖家或商品黑名单 |
| `guard status` / `guard reset` | 查看或重置连续失败熔断状态 |
| `watchlist` / `history` | 查看监控清单或历史采集记录 |
