# Changelog

本文件记录 LLM Wiki + Lexi 的重要变化。日期使用 `YYYY-MM-DD`。

## 0.6.3 — 2026-12-29

### Fixed

- **macOS `install.sh` 的 bash 3.2 兼容性 bug**：`echo "✓ 找到 Python $ver：..."` 中未加花括号的 `$ver` 紧跟全角冒号，macOS 自带 bash 3.2.57 会把全角字符当成变量名的一部分，在 `set -u` 下触发 `unbound variable` 退出。改为 `${ver}`，并用 Git Bash `bash -n` 验证语法；这也是所有 macOS 版本的 `install.sh` 的同一个问题。
- 增加版本 0.6.3；无其他行为改动。

### Notes

- 这是 v0.6.0 引入 macOS `install.sh` 时就存在的脚本 bug，不是 v0.6.2 才新增；v0.6.2 的完整打包仍然有效，但如果要使用 macOS 安装器请直接用 v0.6.3。

## 0.6.2 — 2026-12-29

### Fixed

- 补回 macOS 整合时遗漏的 `lexi_retry.build_repair_prompt` 参数（`extra_note`、`scope_label`）：v0.6.1 在校验失败走自动修复重试时会抛 `TypeError`。批次修复反馈测试一并补回。
- `payload/requirements.txt` 补回 `pymupdf`、`python-docx`、`openpyxl`、`python-pptx`、`rapidocr_onnxruntime`：Windows 全新安装（bootstrap pip install）此前只会装 UI 依赖，导致 PDF/Office/OCR 全部降级。
- 补回 `lexi_graph.cleanup_maps`（知识地图保留最近 30 份）；补回运行页的“批次 i / n”显示、`sources/` 保护相关的 `.gitignore` 条目，以及 `prompts/整理DSH对话.md` 中不在任务内再次 export 的修正。
- 补回 `tests/test_batches.py`、`tests/test_source_guard.py`、`tests/test_sources.py`，测试数 71 → 82。

### Notes

- 这是把另一对话的 macOS 提交与之前本地 v0.6 批次合到一起时漏带的文件补齐；不需要重新做 macOS 适配本身。
- 仍需要在真实 Mac 上做一次端到端验收；当前 Windows CI 通过，但不能替代真机运行。

## 0.6.1 — 2026-12-29

### Fixed

- **重新打包 v0.6.0 的 Release 安装包**：原资产错误地只含 `payload/` 内容（47 个文件，没有 `install.sh`、`install.cmd`、`bootstrap.py`、`VERSION`，也没有外层目录），按 Release 说明运行 `bash install.sh` 会找不到文件。v0.6.1 的 zip 恢复为完整安装包结构（`llmwiki-mvp/install.sh`、`install.cmd`、`bootstrap.py`、`payload/` 等），并修正 macOS 安装说明的路径。
- 修复版本不同步：`VERSION`/`doctor.py` 为 0.6.0，但 `lexi_update.APP_VERSION` 与 `bootstrap.VERSION` 仍为 0.5.3，导致 CI 失败，自更新也可能判断错误。现在统一为 0.6.1。
- 自更新必需文件清单补上 `lexi_instance.py`、`lexi_batches.py`、`lexi_sources.py`、`lexi_platform.py`，避免不完整的更新包覆盖现有 `tools/`。
- README 与 `payload/README.md` 补上 macOS 前提、`bash install.sh` 安装步骤、macOS Python 3.12+、无需管理员权限、以及 Linux 暂无正式安装脚本的限制；更正了旧的“只支持 Windows”和 0.5.3 版本号。

### Notes

- 本次是打包/版本/文档修复，不改变 macOS 适配逻辑本身；macOS 仍未在真实 Mac 上完成端到端验证，CI 只在 Windows runner 上跑单元测试。
- v0.6.0 的 Release 与 tag 保留为历史，但建议所有用户使用 v0.6.1。

## 0.6.0 — 2026-12-29

### Added

- **macOS 全面支持**：新增 `tools/lexi_platform.py` 平台抽象层，统一 Windows / macOS / Linux 差异。
  所有 Windows 专有调用（字体、DSH 路径、单实例锁、窗口管理、进程终止）都通过该模块适配。
- **macOS 安装脚本** `install.sh`：一键安装知识库模板、创建 venv、安装依赖。
- 单实例锁在 macOS 上使用 `fcntl.flock` + PID 校验，进程退出自动释放。
- UI 字体在 macOS 上自动切换为 PingFang SC / SF Pro Display。
- DSH CLI 路径探测支持 macOS（`/Applications/DeepSeek Harness.app/...`）。
- Obsidian 路径探测支持 macOS（`/Applications/Obsidian.app/...`）。

### Changed

- `tools/lexi_instance.py`：重构为跨平台，通过 `lexi_platform` 提供锁。
- `tools/dsh_wiki_button.py`：`find_dsh_paths`、`enable_window_rounding`、`center_window`、
  `install_icon_copy` 等函数委托给 `lexi_platform`；字体名不再硬编码。
- `tools/lexi_jobs.py`：`kill_process_tree` 委托给 `lexi_platform`。
- `tools/doctor.py`：不再要求 Windows；venv 路径适配；快捷方式检查仅 Windows 运行；
  平台检查改为 PASS 所有已支持系统。

### Notes

- Windows 功能不受影响；所有现有功能在 macOS 上可用（图形界面、拖放、对话整理、文件提交）。
- macOS 上不需要管理员权限；`lexi_admin.py` 已有非 Windows 的 no-op 路径。
- `tkinterdnd2` 在 macOS 上如不可用，Lexi 自动回退到文件选择对话框。

## 0.5.3 — 2026-12-29

### Added

- **记住管理员权限选择**：第一次在弹窗点 `以管理员身份重启` 并成功启动后，把 `admin_auto_elevate: true` 写入 `.llmwiki/lexi_config.json`；以后每次以普通权限启动时，直接请求 Windows UAC，不再弹出 Lexi 的中间选择窗口。
- 设置 → `运行权限` 新增复选框“以后启动自动申请管理员权限（直接弹 Windows UAC）”，可随时关闭；模型选择保持不动。
- 自动提权启动会带上 `--lexi-elevation-attempt` 标记，避免在异常的非管理员子进程中反复自动重启；如果用户在 UAC 取消，会继续以普通权限运行并给出提示，设置页仍可手动申请。

### Notes

- Windows 每次启动仍需在 UAC 里点“是”（除非系统已通过其他方式允许该程序提权），这是 Windows 的安全限制；Lexi 不再额外让人选一次。
- 0.5.2 及更早版本没有保存管理员偏好；升级到 0.5.3 后第一次点一次“以管理员身份重启”，以后才会自动走 UAC。
- 整理模型原来就已经是选一次永久记住，不受本改动影响。

## 0.5.2 — 2026-12-27

### Added

- Windows 管理员权限提示：Lexi 以普通权限启动时会弹出“需要管理员权限”窗口，可点“以管理员身份重启”触发 Windows UAC；设置页也会显示当前运行权限并提供申请入口。
- 整理失败且错误是 `AUTH: Authentication Fails / API key invalid` 一类的凭据认证失败时，如果当前不是管理员，会自动弹出权限申请窗口（仍可取消）。普通权限下 DSH 可能读不到已保存的 API Key，这个窗口用于先尝试管理员权限，而不是直接重复失败。
- 初始化 UAC 重启使用同一个 Python 解释器与 `tools/dsh_wiki_button.py`，带着库目录；不会修改模型选择、配置或知识库。

### Notes

- 管理员权限是否必需取决于这台电脑上 DSH 保存凭据的方式；如果普通权限本来能正常调用，可以直接“暂不”。取消 UAC 后 Lexi 仍可继续以普通权限使用。
- 要应用管理员权限，需要重启 Lexi；升级到 0.5.2 后请正常关闭并重新打开一次。

## 0.5.1 — 2026-12-27

### Fixed

- 模型目录探针现在等到 provider 与模型列表连续稳定后才返回；修复 DSH 刚启动/更新时只拿到尚未加载完的 provider 列表，从而报“没有检测到任何可用模型”的竞态。
- 模型目录读取失败会自动重试 2 次（短暂退避），并保留上次的 `.llmwiki/lexi_models.json` 缓存；有缓存时模型页仍显示上次的列表。
- DSH 正在启动/更新时 `--dump-config` 失败的错误摘要不再只显示最后一行 `Node.js v24.22.3`：会提取 `Error / Cannot / ENOENT` 等有用行，并提示稍等后再点“刷新模型列表”。
- 模型页遇到读取失败且有缓存时继续列出缓存模型，不再把整页变成一条错误；错误提示会区分“暂时失败，可刷新重试”。

### Verified

- 在实际 DSH `0.3.0-rc.5` 组合下连续 5 次探测稳定得到 DeepSeek 账号 2 个 + Token Plan 13 个模型，单次约 4–5 秒；此前的探测会在空目录和完整目录之间随机失败。

## 0.5.0 — 2026-12-27

### Added

- Lexi 改成页面式界面：**首页 / 运行中 / 结果 / 选择模型 / 历史 / 设置**。首页只看“现在要做什么”和一个主按钮；进行中、结果、历史都是独立页面，不再把所有卡片堆在首页。
- Lexi 自己选择整理模型：启动时通过 DSH 的运行时模型目录检测你已配置的模型（按 DeepSeek 账号、Token Plan 等来源分组），不用复制 DSH 的当前默认。
- **模型选择会保存**到 `.llmwiki/lexi_config.json`，重启后继续沿用；首次使用要先选一次，不自动替你选。未保存选择时，开始整理会带你到模型页。
- 模型名旁边的小箭头 `⌄` 打开模型列表；每个模型显示来源与默认思考档位，`（推荐）` 标在推荐模型右侧，悬停可看根据当前待整理来源量算出的推荐理由。
- 任务评估：按待整理来源数量、纯文本字数、其他文件大小、图片和前 lint 状态给出轻量 / 中等 / 繁重；推荐会随任务变化，但**不会自动改你已经保存的模型**。
- 智能重试：临时网络/限流错误自动退避重试（最多 3 次）；模型已返回但 lint / 来源台账未通过时先回滚，再带上具体错误反馈让同一模型修复重试一次；认证失败、额度耗尽、模型不存在、用户取消不重试，也不会擅自换模型。
- 模型适配提示：在 Qwen / GLM 等非 DeepSeek 模型的任务提示词末尾追加一段简短的校验检查清单（frontmatter、脚注、双链、lint 后再 mark），不复制核心规则。
- 成功整理后生成“本次知识地图”：比较任务前后的 wiki 页面与 `[[双链]]`，在结果页打开一个可视化窗口（新增/更新/相邻已有页面、新增连线），并列出新增与更新页面。地图只写 `.llmwiki/knowledge-maps/`，不写进 wiki 本身。
- 加入 `quality_cases.json` 与 `tools/lexi_quality.py`：合成的知识质量回归用例与机械校验（关键词、禁用词、脚注数、frontmatter）。语义质量仍需评审模型或人工复核，尚未自动跑付费模型评测。

### Changed

- 自更新入口从首页页脚移到“设置”；更新检查与安装仍在后台线程执行，不打断正在进行的整理。
- doctor 会读取 Lexi 保存的模型选择，并用它检查模型/provider 与做 `--probe-model`；不再要求 Lexi 模型与 DSH 桌面端当前默认一致。
- 模型目录缓存在 `.llmwiki/lexi_models.json`；`lexi_config.json` 只存 provider/model/思考档位/显示名，不存任何凭据。

### Notes

- 模型列表来自 DSH 运行时的 llm 注册表探测（临时插件，只读，无模型请求），DSH 未来改内部接口时需要随兼容层更新；读取失败会保留上次的目录缓存。
- 新页面与推荐仍是规则版，推荐质量会在质量回归集跑多模型后校准。本次未运行付费模型横评。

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

## 升级指南（0.2.2 及更早 → 0.6.3）

**0.3.0 才加入 `检查更新` 按钮。0.2.2 及更早的库没有这个按钮，需要手动更新一次到 0.6.3；之后就能在 Lexi 内自更新。**

1. 完全关闭 Lexi（包括“整理详情”窗口）。
2. 打开 [Releases](https://github.com/xiaohan-svg/llmwiki-lexi/releases/latest)，下载 `llmwiki-mvp-0.6.3.zip`，解压到一个新文件夹。
3. 确认解压目录里的 `VERSION` 文件是 `0.6.3`，不要复用旧安装包。
4. 把解压目录 `payload\tools\` 下的**全部文件**复制到现有库的 `tools\`，选择“替换目标中的文件”。核心运行文件有：
   - `dsh_wiki_button.py`
   - `lexi_ui.py`、`lexi_models.py`、`lexi_retry.py`、`lexi_graph.py`、`lexi_admin.py`（0.5.x 新增）
   - `lexi_jobs.py`、`dsh_compat.py`、`lexi_update.py`、`doctor.py`
   - `quality_cases.json`、`lexi_quality.py`（质量回归集，可选）
5. 重新双击桌面上的 Lexi 快捷方式。首页“整理模型”一行应显示 `选择整理模型 ⌄`；第一次开始整理前要先选一个模型。
6. 之后的版本：在 Lexi 点右下角“设置” → “自更新” → `检查更新`；如果有新版，按钮会显示 `更新到 vX.Y.Z`，再点一次才会下载并安装，完成提示后重启 Lexi。

例如库在 `C:\Users\chily\Documents\LLMWiki`：

```bat
xcopy /E /I /Y "<解压目录>\payload\tools" "C:\Users\chily\Documents\LLMWiki\tools"
```

注意事项：

- **不要运行 `install.cmd`**，它是给全新安装用的。
- 不需要重建 Obsidian 库、重新登录 DSH 或重新配置模型。
- 不要修改或删除 `sources\`、`wiki\`、`.obsidian\`，也不需要手动处理 `.llmwiki\dsh_headless_compat.yml`。
- 如果覆盖时提示文件正在使用，先彻底退出 Lexi；仍然占用时，在任务管理器里结束命令行包含 `dsh_wiki_button.py` 的那个 `pythonw` 进程后再重试。
- **0.3.0–0.4.1 用户不需要手动覆盖**：在 Lexi 右下角点 `检查更新`，再点 `更新到 v0.6.3`，重启即可（0.5.0 起更新入口移到“设置”）。
- **0.5.0–0.5.2 用户**：打开 Lexi 的 `设置 → 自更新 → 检查更新`，再点 `更新到 v0.6.3`，重启即可。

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
