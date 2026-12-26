# Changelog

本文件记录 LLM Wiki + Lexi 的重要变化。日期使用 `YYYY-MM-DD`。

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
