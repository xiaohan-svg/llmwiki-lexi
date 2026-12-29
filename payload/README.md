# LLM Wiki 框架（Obsidian 原生版）

本库按 [lucasastorian/llmwiki](https://github.com/lucasastorian/llmwiki) 的方法搭建：把原始资料放在只读的 `sources/`，由 AI 编译和维护 `wiki/`，用脚注追溯来源，用 Obsidian 双链形成知识图谱。

这是一个干净的初始库，没有预置的个人来源、主题或知识页。**Windows 安装器**会自动准备好下面的基础环境；**macOS 的 `install.sh`** 会复制本模板、创建 `.llmwiki/venv`、安装依赖并初始化 DSH 归档基线、生成 `lexi.sh`，但不会自动注册 Obsidian 或修改 DSH profile。

- Obsidian 库已经创建；用 Obsidian 打开即可。
- `dsh-obsidian` 插件已安装到 DSH 桌面 profile，并绑定到本库。
- Lexi 的 Python 环境位于 `.llmwiki/venv`，桌面已有 `Lexi` 快捷方式。
- Lexi 使用 DSH 的 `llmwiki` headless profile，不会覆盖你已有的 `headless` profile。
- DSH 对话归档基线已设置为安装时刻；只归档此后的新对话。

> 这里采用的是 **Obsidian 原生框架**，不是上游的完整应用部署。本库没有 llmwiki 的 Web 应用、MCP 服务或 SQLite 索引；浏览和检索使用 Obsidian 自带的搜索、双链和关系图，`tools/llmwiki.py` 负责来源扫描、进度记录和规范检查。

## 快速开始

1. 打开桌面上的 **Lexi**，点击“开始整理新增对话”；或者把资料拖入 Lexi 的虚线框并点击“提交并编译”。
2. 也可以把 PDF、Word、Markdown、文本、表格、图片、网页剪藏等原始资料直接放进 `sources/`。保留原始文件名，不要移动或改写原件。
3. 在 Obsidian 中可以打开 [[wiki/overview|LLM Wiki 总览]] 查看编译结果。
4. 想手动运行工具时，使用安装好的 Python 环境：

   ```powershell
   .\.llmwiki\venv\Scripts\python.exe tools\llmwiki.py scan
   .\.llmwiki\venv\Scripts\python.exe tools\llmwiki.py lint
   ```

   macOS 使用 `.llmwiki/venv/bin/python tools/llmwiki.py scan` / `lint`。

5. 对 DSH agent 说：

   > 请阅读根目录的 `AGENTS.md`，先运行来源扫描，再按其中的工作流整理新增来源。

## 目录结构

```text
.
├── README.md                    # 本说明
├── AGENTS.md                    # AI 维护者必读的操作手册
├── CLAUDE.md                    # Claude Code 入口，指向 AGENTS.md
├── sources/                     # 原始资料区（只读，AI 不得修改）
│   └── dsh/                     # DSH 对话自动归档（Lexi 生成）
├── wiki/                        # 编译后的知识页
│   ├── overview.md              # 总枢纽页
│   ├── concepts/                # 概念
│   ├── entities/                # 实体
│   ├── comparisons/             # 对比（按需）
│   └── assets/                  # 可选：SVG 等自制附件
├── templates/                   # Obsidian 模板
├── prompts/                     # 交互式、自动整理和维护提示词
├── tools/
│   ├── llmwiki.py               # 来源扫描、标记、规范检查
│   ├── dsh_sync.py              # DSH 对话归档
│   ├── dsh_wiki_button.py       # Lexi 一键按钮程序
│   ├── dsh_compat.py            # DSH headless 认证/ provider 配置跨版本兼容
│   ├── lexi_update.py           # Lexi 自更新（下载、校验、备份、替换 tools）
│   └── doctor.py                # 部署自检
└── .llmwiki/
    ├── README.md                # 运行状态目录说明
    ├── lexi_config.json         # Lexi 使用的 DSH profile（可选）
    ├── state.json               # 来源处理状态（由工具维护）
    └── dsh_state.json           # DSH 对话归档基线和轮次进度
```

## 日常工作流

### 整理新来源

1. 把资料放进 `sources/`，或使用 Lexi 的文件提交功能。
2. 运行来源扫描，查看新增、变更和缺失的来源。
3. 使用 [[prompts/整理新来源|整理新来源提示词]]，或让 AI 按 `AGENTS.md` 整理。
4. AI 会阅读来源、创建或更新概念页和实体页、补充脚注与双链、更新总览。
5. 检查通过后，用 `python tools/llmwiki.py mark --all-changed` 标记已处理来源。

一份有价值的来源通常会涉及 5–15 个知识页；不要只做一份摘要。也不要把一次性的聊天回答直接当成知识页：有长期价值的回答应该被整理、引用并链接进 wiki。

### 提问与归档

向 DSH agent 提问时，要求它先在 `wiki/` 检索、必要时回到 `sources/` 核对，再用脚注给出处。一个有长期价值的回答应整理成新的知识页，并更新相关页面和总览。

### 定期维护

使用 [[prompts/维护检查|维护检查提示词]]，或运行：

```powershell
.\.llmwiki\venv\Scripts\python.exe tools\llmwiki.py lint
```

`lint` 会检查 frontmatter、脚注与来源引用、内部链接、孤立页、未引用来源和视觉元素等。错误必须修复，警告按维护债务逐项处理；随后还要进行语义检查：矛盾、过时结论、遗漏的概念页、薄弱的综合和缺失的交叉引用。

### 自动维护

- 交互式整理：复制 [[prompts/整理新来源|整理新来源提示词]] 的内容。
- 每晚自动整理：复制 [[prompts/每晚自动整理|每晚自动整理提示词]]，配置到 Claude Code Routines、Codex 或其他 AI 客户端的定时任务中。
- 也可以使用 Windows 任务计划程序调用你常用的 AI CLI；请确保命令从本库根目录启动，并在结束时检查 `lint` 结果。
- 定时任务只应在全部来源处理完且 `lint` 没有错误后，才运行 `mark --all-changed`。
- 手动触发：使用桌面上的 Lexi 快捷方式。

本框架的详细规则以 [[AGENTS|AI 操作手册]] 为准，模板位于 `templates/`。Obsidian 的“模板”核心插件已设置为使用该目录。

## Lexi 手动按钮

双击桌面快捷方式 **Lexi** 后，界面分为 首页 / 运行中 / 结果 / 历史 / 设置 / 选择模型：

- 点击“开始整理新增对话”会把 DSH 之后完成的顶层对话归档到 `sources/dsh/`，再按 `prompts/整理DSH对话.md` 自动整理。
- 把文件拖入虚线框（或点击框选择文件）后，“提交并编译”变得可用；点击后文件会复制到 `sources/`，再按 `prompts/整理提交文件.md` 整理。原文件保留，不移动；同名且内容相同的文件跳过，同名但内容不同的文件自动改名，不会覆盖已有来源。
- 整理成功后进入“结果”页：可看完整汇报、按钮校验、任务日志和本次知识地图。

### 整理模型

- 首次开始整理前，点首页的“选择整理模型 ⌄”或直接点开始整理；Lexi 会读取 DSH 当前实际可用的模型（按 DeepSeek 账号、Token Plan 等来源分组），不会自动替你选。
- 选中后会记住 provider、模型、默认思考档位，重启沿用；只有你再次手动选择才改变。它不会再跟随 DSH 当前会话/桌面默认。
- 模型列表每行显示来源和默认思考档位。只有本次最合适的模型右边有 `（推荐）`，鼠标悬停该标记会显示推荐理由（按当前待整理来源量、大小、图片和 lint 状态估算轻量/中等/繁重）。
- DSH 刚启动或更新时模型目录可能尚未加载完：Lexi 会自动重试 2 次并等待目录稳定；读取失败时保留上次的模型目录缓存，仍可看到上次的模型，稍后再点“刷新模型列表”。
- 推荐只是建议，永远不会改你保存的模型；保存过的模型当前不可用时首页会提示重新选择，不会悄悄换掉。

### 任务进度、取消与回滚

- 整理时进入“运行中”页：阶段、模型、耗时、尝试次数、思考轮数、工具调用次数和已上报 token 用量。
- “取消整理”会终止 DSH headless 进程树，并自动把 `wiki/`、`state.json`、`dsh_state.json` 和 `lexi_last_run.json` 恢复到任务开始前的快照。
- 临时网络/限流错误自动退避重试（最多 3 次）；模型返回但 lint / 来源台账未通过时先回滚，带错误反馈让同一模型修复重试一次。认证失败、额度耗尽、模型不存在、用户取消不重试，也不会自动换模型。
- 整理失败、超时、或返回后未通过校验会自动回滚；`sources/` 中新加入的原始文件会保留，不会被删除。
- 结果页有“重试上一次”和“任务日志”；“历史”页保留最近 30 次摘要。

### 本次知识地图

整理成功后，结果页的“查看本次知识地图”比较任务前后的 wiki 页面和 `[[双链]]`：白节点=新增页面，浅灰=更新页，暗灰=相邻已有页，亮线=新增双链；右侧列出新增/更新页面和新增连线。快照和图保存在 `.llmwiki/knowledge-maps/`，不写进 wiki，也不是 AI 的思考过程。

### 管理员权限

部分 Windows 电脑上，Lexi 需要以管理员身份运行才能读取 DSH 保存的 API Key / 登录凭据；普通权限下整理会报 `AUTH: Authentication Fails`、`api key ... is invalid` 或 401，并自动回滚。

Lexi 0.5.2 起，以普通权限启动会弹出“需要管理员权限”窗口；点 `以管理员身份重启` 并确认 Windows UAC。设置页 → `运行权限` 也会显示当前权限并可再次申请。选择“暂不”则继续以普通权限运行；如果之后因凭据认证失败结束，结果页上方会再弹出该申请窗口。管理员重启不会改变模型选择或知识库。

Lexi 0.5.3 起会**记住管理员选择**：第一次成功点 `以管理员身份重启` 后，以后每次普通权限启动会直接请求 Windows UAC，不再弹 Lexi 的中间窗口（Windows 仍要求每次 UAC 点“是”）。设置页的“以后启动自动申请管理员权限（直接弹 Windows UAC）”复选框可随时关闭/重新开启；`admin_auto_elevate` 存在 `.llmwiki/lexi_config.json`，不影响模型选择。

### 自更新

Lexi 0.5.0 起，打开右下角 `设置` → `自更新` → `检查更新`。发现新版本后按钮会变成 `更新到 vX.Y.Z`，再点一次才会下载安装。它会校验 GitHub Release 的 SHA-256，备份旧 `tools/` 到 `.llmwiki/update-backups/`，只更新 `tools/` 里的运行代码和资源，然后提示重启 Lexi。更新不会修改 `sources/`、`wiki/`、`.obsidian/`、`prompts/`、`templates/`、`AGENTS.md` 或个人状态。

## DSH 兼容层

DSH 从 `0.2.1-alpha.2` 起，随附的 headless 组合默认禁用已保存凭据（`credentials` / `authorization` / `deepseek-account` 等）。旧 profile 在这类版本上会报 `ACCOUNT_SIGN_IN_REQUIRED`，即使桌面端已经登录。

另一个常见问题：桌面端在“模型”设置里使用 qwen 等 pi-ai 提供方时，这些路由（`providers` 字典、自定义网关、DeepSeek API 路由等）只保存在桌面 profile 的 `cordis.patch.yml` 里。只把 provider 名字复制给 headless 会报 `NO_ADAPTER: no adapter registered for provider "qwen-token-plan-cn"`。

Lexi 每次调用 headless 前会读取 DSH 当前实际组合和桌面 profile 的 patch，并生成 `.llmwiki/dsh_headless_compat.yml`：

- 发现存储认证插件被禁用时，临时恢复 `credentials` / `authorization` / `deepseek-account` 等；
- 继承 `llm-pi-ai`（qwen 与自定义 provider 字典）、`llm-deepseek` 等 LLM adapter 配置；不继承 UI 设置。
- Lexi 0.5.0 起，`agent-default-model` 用你在 Lexi 保存的整理模型覆盖，不再跟随桌面默认；若还没选模型则必须先选择。

该文件只在本次调用中通过 DSH 官方的 `--patch` 生效。它不修改 DSH profile，也不复制凭据值；核心逻辑在 `tools/dsh_compat.py`。

## 部署自检

本库带有一个只读自检脚本：

```powershell
.\.llmwiki\venv\Scripts\python.exe tools\doctor.py
.\.llmwiki\venv\Scripts\python.exe tools\doctor.py --probe-model
```

macOS 使用 `.llmwiki/venv/bin/python tools/doctor.py`（同样可加 `--probe-model`）。

默认只检查本地配置；`--probe-model` 会通过 DSH headless 发送一个极小的 `READY` 请求来验证登录和模型线路。它会检查 Lexi 已选整理模型、DSH、Obsidian、provider 配置是否会被继承、DSH 当前组合是否禁用了存储凭据、Lexi 兼容层是否可用、`dsh-obsidian` 绑定、快捷方式、Lexi 依赖和 wiki lint。

## 运行环境

- Windows 10/11 或 macOS。
- Obsidian 桌面端。
- DSH 桌面端已配置可用模型：DeepSeek 账号、DeepSeek API Key，或 qwen 等 pi-ai provider；第三方 provider 的 API Key 需已保存在 DSH 中。Lexi 0.5.0 起让你在模型列表里选一个并记住，不再每次跟随桌面端默认。
- Windows 安装器要求 Python 3.14+；macOS `install.sh` 查找 Python 3.12+。两者都会把 Lexi 依赖装进 `.llmwiki/venv`。
- Lexi 依赖 `customtkinter`、`tkinterdnd2` 和 `Pillow`。

如果桌面快捷方式的图标显示为空白，请确认快捷方式图标指向 `%LOCALAPPDATA%\Lexi\lexi.ico`，并刷新 Windows 图标缓存。
