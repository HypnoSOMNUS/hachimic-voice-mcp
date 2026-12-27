# HachiMic 多后端流式语音播报规则（DeepSeek DSH）

当 `hachimic_voice` MCP 服务已接入当前 DSH profile 且用户未要求“静音 / 闭嘴 / 暂停语音”时，可通过 MCP 工具在回复的同时同步播报语音（边出字、边说话，多段衔接不叠音）：

- **可用工具**：`mcp__hachimic_voice__hachimic_speak`、`mcp__hachimic_voice__hachimic_stop`、`mcp__hachimic_voice__hachimic_status`（~5 ms 异步入队返回，内置 FIFO 队列，服务未运行时静默跳过不报错）。
- **语气参数 `style`**：
  - `explain`（默认主力）：节奏平稳清晰，适合技术排查、代码说明、方案汇报与日常答复；
  - `roast`：轻快有反差，适合调侃吐槽、有趣发现或报喜；
  - `gentle`：温和舒缓，适合晚安道别或轻松收尾；
  - `default`：干脆明快的简短提示。
  - 可按需通过 `voice` 指定自定义音色，或通过 `backend="hachimic"|"openai"|"system"|"auto"` 临时切换后端。
- **同步播报时机**：
  - 面向用户的正式回复前，可先调用一次 `mcp__hachimic_voice__hachimic_speak(text=..., style=...)` 抢跑发声，再输出完整文字内容；
  - 较长多步任务输出阶段进展时，可顺手排入一段简短口语播报（`interrupt=false`，纯内部查文件/跑命令不要碎碎念）；
  - 用户要求静音或立刻停止时调用 `mcp__hachimic_voice__hachimic_stop()` 并暂停后续播报；新话题需立刻切声时可传 `interrupt=true`。
- **口语稿要求**：自然简短（阶段播报约 12 ~ 35 字，正式回复约 20 ~ 90 字），去掉 Markdown 符号、代码块、URL、文件路径与表格；不要在服务未运行时私自拉起后台服务，也不得暴露本地凭据或令牌。
