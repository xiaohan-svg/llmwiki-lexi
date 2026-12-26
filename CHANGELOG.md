# Changelog

本文件记录 LLM Wiki + Lexi 的重要变化。日期使用 `YYYY-MM-DD`。

## 0.4.1 — 2026-12-27

### Fixed

- `active_job.json` 现在由 Lexi 在任务开始前写入、每 250ms 更新心跳、完成后立即清除；旧进程异常退出留下的标记超过 60 秒会被自动忽略，不会阻塞新任务。
- `job_history.jsonl` 改为上下文管理器写入，消除 Windows 上未关闭文件句柄导致的 ResourceWarning。
- 补充任务快照边界、工具阶段翻译、任务心跳和历史写入的回归测试。

## 0.4.0 — 2026-12-26

### Added

- Lexi 整理任务新增 `当前任务` 卡片：实时显示当前阶段、模型/provider、耗时、思考轮数、工具调用次数和已上报的 token 用量。
- 接入 DSH `--json` 事件流；界面可查看任务过程日志与历史记录（`.llmwiki/job_history.jsonl`）。
- `取消整理`：终止 DSH headless 进程树，并自动把 `wiki/`、`state.json`、`dsh_state.json`、`lexi_last_run.json` 恢复到任务开始前的快照。
- 任务失败、超时或整理结果未通过 lint / 来源台账校验时，也自动回滚；`sources/` 中新加入的原始文件不会因回滚被删除。
- 失败后提供“重试上一次”按钮；整理历史的保留最近 30 条。

### Fixed

- 整理运行时界面会禁用自更新操作，避免与整理并行争抢文件。
- 日志文件名按 job 区分，避免同一秒内多次失败互相覆盖。

### Notes

- 回滚只覆盖 `wiki/` 与三个状态文件；不会动 `sources/`、`.obsidian/`、`tools/`、`prompts/`、`templates/` 和 `AGENTS.md`。

## 升级指南（0.2.2 及更早 → 0.4.1）

**0.3.0 才加入 `检查更新` 按钮。0.2.2 及更早的库没有这个按钮，需要手动更新一次到 0.4.1；之后就能在 Lexi 内自更新。**

1. 完全关闭 Lexi（包括“整理详情”窗口）。
2. 打开 [Releases](https://github.com/xiaohan-svg/llmwiki-lexi/releases/latest)，下载 `llmwiki-mvp-0.4.1.zip`，解压到一个新文件夹。
3. 确认解压目录里的 `VERSION` 文件是 `0.4.1`，不要复用旧 0.2.x 安装包。
4. 打开解压目录的 `payload\tools\`，把这五个文件复制到现有库的 `tools\`，选择“替换目标中的文件”：
   - `lexi_update.py`
   - `dsh_wiki_button.py`
   - `dsh_compat.py`
   - `doctor.py`
   - `lexi_jobs.py`（新增）
5. 重新双击桌面上的 Lexi 快捷方式。右下角应显示 `v0.4.1` 和 `检查更新`。
6. 之后的版本：点 `检查更新`；如果有新版，按钮会显示 `更新到 vX.Y.Z`，再点一次才会下载并安装，完成提示后重启 Lexi。

例如库在 `C:\Users\chily\Documents\LLMWiki`：

```bat
copy /Y "<解压目录>\payload\tools\lexi_update.py" "C:\Users\chily\Documents\LLMWiki\tools\"
copy /Y "<解压目录>\payload\tools\dsh_wiki_button.py" "C:\Users\chily\Documents\LLMWiki\tools\"
copy /Y "<解压目录>\payload\tools\dsh_compat.py" "C:\Users\chily\Documents\LLMWiki\tools\"
copy /Y "<解压目录>\payload\tools\doctor.py" "C:\Users\chily\Documents\LLMWiki\tools\"
copy /Y "<解压目录>\payload\tools\lexi_jobs.py" "C:\Users\chily\Documents\LLMWiki\tools\"
```

注意事项：

- **不要运行 `install.cmd`**，它是给全新安装用的。
- 不需要重建 Obsidian 库、重新登录 DSH 或重新配置模型。
- 不要修改或删除 `sources\`、`wiki\`、`.obsidian\`，也不需要手动处理 `.llmwiki\dsh_headless_compat.yml`。
- 如果覆盖时提示文件正在使用，先彻底退出 Lexi；仍然占用时，在任务管理器里结束命令行包含 `dsh_wiki_button.py` 的那个 `pythonw` 进程后再重试。
- **0.3.0 及更新用户不需要手动覆盖**：在 Lexi 右下角点 `检查更新`，再点 `更新到 v0.4.1`，重启即可。

## 0.3.1 — 2026-12-26

### Fixed

- 更新检查和更新包下载现在会在网络暂时重置/超时时自动重试最多 3 次；每次重试都会重新开始下载，最终仍以 GitHub Release 的 SHA-256 为准。
- 这样 GitHub 连接短暂失败时，Lexi 不必一定要用户手动再点一次“重试更新”。

### Verified

- 用真实的 v0.3.0 Release 从临时 0.2.2 vault 更新到 0.3.0，下载与替换成功；该网络环境中曾出现一次连接失败，重试逻辑即为此而加。

## 0.3.0 — 2026-12-26

### Added

- Lexi 窗口右下角新增 `检查更新`：对比 GitHub 最新 Release；发现新版后再点一次才会下载并安装。
- 新增 `tools/lexi_update.py`：校验 Release 的 SHA-256，备份旧 `tools/` 到 `.llmwiki/update-backups/`，只更新 `tools/` 下的代码和资源，失败自动回滚；下一次启动 Lexi 生效。
- 支持 `python tools/lexi_update.py --check` 和 `--apply` 独立运行。
- 新增 `tests/` 与 GitHub Actions Windows CI：回归认证/ provider 继承、更新包校验、备份回滚和版本同步。
- update 状态记录写入 `.llmwiki/lexi_update_state.json`（已加入模板忽略规则）。

### Changed

- doctor 把桌面模型选择视为运行时镜像：Lexi 0.3.0 会用桌面端当前 provider/model，静态 headless profile 的旧值不再误报不一致。
- provider 配置继承只对非内置 DeepSeek 路由做强制检查；只有 DeepSeek 账号时，桌面里额外配置的 qwen 路由会被提示但不会把当前状态误判为失败。

### Not included

- 自更新只替换 `tools/` 下的运行代码和资源；不更新 `prompts/`、`templates/`、`AGENTS.md` 或个人的 `.obsidian/` 设置，也不会改 `sources/`、`wiki/`。

## 0.2.2 — 2026-12-26

### Fixed

- 修复桌面端使用 qwen 等 pi-ai / 自定义 provider 时，Lexi 报 `NO_ADAPTER: no adapter registered for provider "..."` 的问题。
- Lexi 每次调用 headless 前读取桌面 profile patch，并通过 `--patch` overlay 继承当前 `agent-default-model`、`llm-pi-ai` 的 `providers` 字典（含 qwen 路由与自定义网关）和 `llm-deepseek` 等 LLM adapter 配置。
- 只继承模型相关条目，不继承 UI 设置，不复制凭据值；不修改桌面或 headless 的 DSH profile。
- doctor 增加 provider 配置继承检查，`-ProbeModel` 会用同一继承 overlay 做实际验证；旧版 Lexi 会被提示升级。

### Verified

- 在隔离的 DSH 0.3.0-rc.5 组合中，用 pi-ai 自定义 provider 验证：未继承时是 `NO_ADAPTER`；继承配置后进入凭据校验（`MISSING_CREDENTIAL`），说明 adapter 路由已注册。
- 当前 DSH `deepseek-account` 路径继续通过，最小 `READY` 请求成功。

## 0.2.1 — 2026-12-26

首个公开版本（Apache-2.0）。

### Fixed

- DSH 0.3.0-rc.5 开始，随附 headless 组合默认禁用 `credentials`、`authorization`、`deepseek-account` 等存储认证插件，Lexi 因此报 `ACCOUNT_SIGN_IN_REQUIRED`。
- 新增 `tools/dsh_compat.py`：Lexi 每次运行前读取 DSH 当前生效的 `--dump-config` 组合，只在发现存储认证插件被禁用时，生成 `.llmwiki/dsh_headless_compat.yml` 并以 DSH 官方 `--patch` overlay 临时恢复。
- doctor 增加 headless 存储认证兼容检查，并会在 `--probe-model` 时使用同一个 overlay。
- Lexi 的失败详情增加认证错误诊断；兼容层状态会显示在结果详情和日志中。

### Verified

- DSH 0.3.0-rc.5：headless 最小请求和只读文件工具调用通过。
- DSH 0.2.0-rc.2：原有的无需 overlay 路径保持可用。

## 0.2.0 — 2026-12-24

### Added

- 新增 `tools/doctor.py`、`doctor.ps1`、`doctor.cmd` 部署自检，覆盖 DSH、Obsidian、provider、插件、快捷方式、依赖和 lint；`-ProbeModel` 做最小 headless 认证实测。
- 安装器增加登录预检；安装测试继续使用隔离的临时目录。

### Changed

- 安装器不再把 headless provider 写死为 `deepseek-account`，而是从 desktop profile 的 `agent-default-model` 复制 provider / model / reasoningEffort。
- 安装器在桌面端使用 `deepseek-account` 时，会检查凭据存储中是否存在 DeepSeek 账号授权记录；缺少时在开始写入前停止。

## 0.1.0 — 2026-12-22

首个 Windows MVP：

- 一键安装 LLM Wiki 的干净 Obsidian 模板、DSH headless profile、`dsh-obsidian` 绑定、Obsidian 注册和 Lexi 快捷方式。
- Lexi 支持归档新增 DSH 对话、提交来源文件到 `sources/`，并自动运行 headless 整理。
- 原始来源只读、脚注溯源、Obsidian 双链与 lint 校验。
