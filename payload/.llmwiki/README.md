# .llmwiki

本目录保存 LLM Wiki 的运行状态。它是隐藏目录，Obsidian 默认不会把它当作笔记显示。

- `state.json`：来源处理台账，记录已处理来源的路径、大小、修改时间、SHA-256 和处理时间。
- `dsh_state.json`：DSH 对话归档状态，记录起始时间（`since`）、每个会话已归档到哪个轮次和上次导出时间。由 `tools/dsh_sync.py` 维护，不要手动编辑。
- `logs/`：一键按钮运行 headless 整理时生成的日志（按需生成）。
- `lexi_last_run.json`：Lexi 窗口显示用的最近一次整理结果和完整详情；由按钮程序自动写入，可在界面点击“查看详情”查看，不是知识来源。
- `lexi_config.json`：最近安装的 Lexi 使用的 DSH headless profile 名称（可选）；旧库没有这个文件时默认使用 `headless`。由安装程序写入，不要把它当作知识来源。
- `dsh_headless_compat.yml`：Lexi 每次运行前自动生成的 DSH 兼容 overlay。当 DSH 的 headless 组合默认禁用存储凭据时，它在本次调用中通过 `--patch` 临时恢复 `credentials` / `authorization` / `deepseek-account`；同时继承桌面端当前模型选择与 `llm-pi-ai` / `llm-deepseek` 等 provider 配置（例如 qwen 和自定义网关）。不复制凭据值；由 Lexi 自动维护，不是知识来源，也不需要手动编辑。
- `lexi_update_state.json`：最近一次通过 Lexi 自更新应用的版本、更新时间和旧 `tools/` 的备份位置（按需生成）。
- `update-backups/`：Lexi 自更新前的 `tools/` 备份；更新失败时会用于回滚。
- `lexi_job.json`：Lexi 当前或最近一次整理任务的阶段、模型、耗时、用量和事件；由 Lexi 自动维护。
- `job_history.jsonl`：最近 30 次任务摘要；由 Lexi 自动维护。
- `job-backups/`：Lexi 整理任务开始前的 `wiki/` 与台账快照；任务失败、超时或被取消时用于自动回滚。
- `active_job.json`：界面进程记录的当前任务标记；运行时自动生成。
- `lexi_config.json`：Lexi 的 DSH profile 与最近手动选择的整理模型（只存 provider/model/思考档位/显示名，不含凭据）；重启沿用。
- `lexi_models.json`：最近一次从 DSH 检测到的可用模型目录缓存。
- `knowledge-maps/`：成功整理生成的本次知识增量地图 JSON；不进入 wiki。
- `state.json` 只能通过 `python tools/llmwiki.py mark ...` 更新；`dsh_state.json` 由 `python tools/dsh_sync.py` 更新。不要手动编辑这两个文件。
- 删除 `state.json` 后，所有来源都会在下次 `scan` 时重新显示为“新增”；这不会删除任何原始资料或知识页。
- 删除 `dsh_state.json` 会丢失 DSH 对话归档基线；不要在没有确认的情况下删除。需要重新开始时，应先备份并明确设置新的归档边界。
- 上游 llmwiki 的 `.llmwiki/index.db` 还保存搜索索引、注释、回复和课程进度。本 Obsidian 原生框架不包含这些功能，只用 `state.json` 和 `dsh_state.json` 记录状态。
