---
name: saltfish-monitor
description: 使用本机真实 Chrome 刷闲鱼二手好物并结合图文筛选推荐。当用户要求查看/增删改监控清单（watchlist.yaml）、导入小号 Cookie、立即执行一次闲鱼扫描捡漏、管理黑名单或分析候选商品并弹窗通知时使用。
---

# Saltfish 本地闲鱼好物监控 Skill

本 Skill 让本地 Antigravity Agent 直接作为筛选大脑（EagleEye 多维审阅模式），结合原生 Chrome DevTools Protocol 采集、卖家画像缓存、市场行情统计与 SQLite 去重，完成闲鱼二手好物的智能捡漏与 Windows 桌面弹窗推荐（**无需任何外部 LLM API Key**）。

## 关键路径与命令

- 项目根目录：`d:\develop\loaf\saltfish`
- Python 解释器：`d:\develop\loaf\saltfish\.venv\Scripts\python.exe`
- 监控需求配置：`d:\develop\loaf\saltfish\watchlist.yaml`
- 小号 Cookie 池：`d:\develop\loaf\saltfish\data\accounts\`
- 推荐留存日志：`d:\develop\loaf\saltfish\data\alerts\recommended.md`

---

## 工作流 1：管理用户监控需求与账号策略 (`watchlist.yaml` / `account`)

当用户用自然语言提出想蹲守的新商品或修改要求时：

1. 使用 `read_file` 读取 `d:\develop\loaf\saltfish\watchlist.yaml`。
2. 使用 `edit_file` 更新或新增任务条目，合理拆分：
   - **闲鱼页面原生筛选**：`personal_only`（个人闲置）、`free_shipping`（包邮）、`new_publish_option`（`"最新"` / `"1天内"` / `"3天内"`）、`region`（`"省/市/区"`）、`max_pages`（默认保底 2 页，新商品占比 ≥30% 自动弹性扩至第 3 页）
   - **本地硬过滤条件**：`keyword`、`min_price`、`max_price`、`exclude_pickup_only`（精准拦截“仅限自提 / 仅面交 / 不邮寄”）、`must_include_any`、`must_include_all`、`exclude_words`、`exclude_seller_tags`、`cities`
   - **决策模式**：`decision_mode: "ai"`（默认，由 Antigravity 看图文精审）或 `"keyword"`（结合 `keyword_rules` 自动判定）
   - **会话策略**：`account_strategy`（`auto` / `fixed` / `rotate` / `guest`）与 `account_state_file`
   - **Agent 精审标准 (`ai_criteria`)**：写入自然语言要求。
3. 若用户想避免登录自己的闲鱼主号，可引导其导出小号 Cookie JSON（兼容 `ai-goofish-monitor` 的 Chrome 扩展格式）后导入账号池：
   ```powershell
   d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish account import <json_path> --name alt1
   ```
4. 可运行 `d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish watchlist` 校验配置合法性。

---

## 工作流 2：执行一次完整巡检与 EagleEye 图文筛选

当用户手动让你“刷一下闲鱼”，或定时自动化触发时，严格按以下步骤执行：

### Step 1：运行本地 Chrome 采集脚本
```powershell
d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish scan
```

### Step 2：检查返回 JSON 状态
1. **熔断暂停 (`"paused_by_guard"`)**：
   - 说明任务连续失败已触发 FailureGuard 保护，直接如实告知暂停原因与恢复方法（更新小号 Cookie / 重新登录，或执行 `guard reset`），不要强行刷请求。
2. **遇到登录墙或滑块验证 (`"login_required"` / `"verification_required"`)**：
   - **严禁**尝试绕过验证码、滑块或篡改鉴权检测。
   - 立即通过 `write_file` 将系统告警写入 `d:\develop\loaf\saltfish\data\decisions\pending.json`（只包含 `notifications` 中的 `alert: true` 项），再运行零参数 `apply` 发送桌面与企业微信告警：
     ```json
     {
       "notifications": [
         {
           "title": "闲鱼监控需要手动处理",
           "message": "<返回结果中的 gate_message>",
           "alert": true
         }
       ]
     }
     ```
     ```powershell
     d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish apply
     ```
   - 停止本次巡检并如实汇报。
3. **无新增候选 (`new_candidates == 0`)**：
   - 说明没有通过初筛的新增商品，**不要弹窗打扰用户**，简要汇报扫描、过滤、本轮 OCR 计数（`ocr_scanned_items`、`ocr_matched_reports`、`ocr_hard_rejected`、`ocr_provider`）以及附带的已售巡检结果（`sold_prune` 中若本轮触发）即可。

### Step 3：Antigravity EagleEye 多维精审
当 `new_candidates > 0` 时：
1. 使用 `read_file` 读取返回 JSON 中 `candidates_md` 指向的 Markdown 报告。
2. 若存在 `decision_mode == "keyword"` 且 `keyword_verdict.is_recommended == true` 的商品，可直接对其调用 `notify` 推送（已由脚本自动 `mark`）。
3. 对所有 `decision_mode == "ai"` 的待审商品，逐一调用 `read_file` 查看下载到本地的**全部商品实拍图（尤其是后半段与末尾的爱思助手报告 / 关于本机 / 电池健康度截图）**，并从以下四个维度综合把关：
   - **① 商品成色与图文一致性**：先核对报告中的「本地 OCR 验机/系统截图解析」（机型/地区/无锁/电池健康度、软警告及所用的 GPU/CPU 引擎；硬伤机已在采集期自动拦截，且即使未命中报告也会列出已扫描张数），再看实拍图核查划痕、磕碰、屏幕/镜头状态是否与正文描述一致，排除网图/搬运图。
   - **② 市场行情定位**：结合报告中的「市场行情定位」（本次搜索及近期历史中位数、P25、偏离度），警惕异常低价引流贴或定金贴。
   - **③ 卖家行为逻辑链（关键）**：结合报告中的「卖家完整画像」（注册时长、芝麻信用、`主页抽样统计` 中的手机数码类在售/已售数量、`已售抽样` 列表及置顶的 `中差评记录`），判断是否为真正的个人闲置升级/退坑，揪出前面挂生活杂物、后面批量出手机的隐蔽职业机商/翻新号。
   - **④ 风险标签与性价比**：综合给出 1–10 分主观推荐度与风险提示。

### Step 4：批量写入审阅结果、拉黑贩子并推送通知（推荐使用零参数 `apply`）
> **自动化权限注意事项**：在定时自动化（无值守模式）下，Windows PowerShell 带引号与中文参数的 `mark`/`blacklist`/`notify` 命令会因精确匹配校验失败而被拒绝，**但工作区内 `write_file` 与零参数的 `apply` 命令可稳定放行**。

1. 将本轮所有 `ai` 候选商品的审阅决定（`marks`）、新识别出的职业机商（`blacklist`）以及所有判定为 `approved`（或 `keyword` 自动推荐）的好物通知（`notifications`），通过 `write_file` 一次性写入 `d:\develop\loaf\saltfish\data\decisions\pending.json`：
   - **分层推送规则（代码层硬校验）**：`apply` 会根据 `config.yaml` 的 `notification.min_notify_score`（默认 `8`）自动分层——**仅当 `score >= 8` 时才会推送到企业微信群与 Windows 桌面弹窗并写入 `recommended.md`**；`score` 为 `6–7` 的 `approved` 商品请照常写入 `marks` 与 `notifications`（连同话术），`apply` 会静默将话术落库保留在 Web「逛好物工作台」供闲时翻看，不会刷屏打扰手机。系统风控告警（`alert: true`）不受此限制。
   ```json
   {
     "marks": [
       {
         "item_id": "<item_id>",
         "decision": "approved",
         "reason": "<一句简明判断理由及风险点>",
         "score": 8
       }
     ],
     "blacklist": [
       {
         "kind": "seller",
         "value": "<seller_id>",
         "reason": "<职业机商原因>"
       }
     ],
     "notifications": [
       {
         "item_id": "<item_id>",
         "title": "<价格 + 商品简称>",
         "message": "<核心推荐理由与卖家/行情情况，控制在 60-90 字内>",
         "url": "https://www.goofish.com/item?id=<item_id>",
         "score": 8,
         "inquiry_script": "<仅需进一步确认时填写，1 句 ≤70 字直击版本/无锁/指纹/爱思等关键点>",
         "bargain_script": "<仅需砍价时填写，1 句 ≤60 字礼貌给出合理目标价>"
       }
     ]
   }
   ```
   - **话术与卡片长度规范**：
     - `message` 控制在 **60–90 字**内，避免消息卡片过长刷屏。
     - **仅当该商品需要进一步私聊核实或议价时**，才填写 `inquiry_script`（≤70 字）和 `bargain_script`（≤60 字）；无需沟通的商品这两个字段留空，不硬凑废话。
     - 可在 `config.yaml` 的 `notification.wecom_scripts_mode` 按需切换展示形式：`inline`（默认，话术折叠成 2 行紧凑引用附在主卡片底部）、`split`（主卡片极简 + 单独发一条纯文本话术方便一键复制）、`log_only`（主卡片仅提示已生成，本地 `recommended.md` 用 `<details>` 原生折叠块按需展开查看）。
2. 写入完成后，直接执行**不带任何参数**的 `apply` 命令，脚本会自动完成 SQLite 入库、卖家拉黑、写入 [recommended.md](file:///d:/develop/loaf/saltfish/data/alerts/recommended.md)、触发 Windows 桌面弹窗与企业微信群推送，并将 `pending.json` 归档为 `applied_*.json`：
   ```powershell
   d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish apply
   ```
3. *(交互式终端下如需手动补发单条记录，也可直接使用 `saltfish mark` / `saltfish blacklist add` / `saltfish notify`。)*

---

## 工作流 3：绑定与测试企业微信群机器人（不在电脑旁时手机收提醒）

当用户提供企业微信群机器人的 Webhook URL 时，执行以下命令写入本地忽略文件 `data/secrets.json` 并立即发送测试消息：
```powershell
d:\develop\loaf\saltfish\.venv\Scripts\python.exe -m saltfish wecom bind --url "<webhook_url>" --test
```
- 查看绑定状态（自动脱敏）：`python -m saltfish wecom status`
- 单独发测试消息：`python -m saltfish wecom test`
- 解绑：`python -m saltfish wecom unbind`
