# LLM Wiki + Lexi MVP 安装包

这是 LLM Wiki + Lexi 的 **MVP（最小可用版本）安装包**，支持 **Windows 10/11 和 macOS**。Windows 安装器会在已经安装并登录 DSH、已经安装 Obsidian 的电脑上，把干净的 LLM Wiki 知识库、DSH 的 Obsidian 绑定和 Lexi 一次配置好；macOS 使用 `install.sh` 安装库模板、Python 环境、依赖和 Lexi 启动脚本。

它不安装 Obsidian 和 DSH，也不处理账号登录；Linux 暂未提供正式安装脚本。

当前包版本：**0.6.0**。源码仓库：[xiaohan-svg/llmwiki-lexi](https://github.com/xiaohan-svg/llmwiki-lexi)。

## 下载

普通用户请到 [GitHub Releases](https://github.com/xiaohan-svg/llmwiki-lexi/releases/latest) 下载 `llmwiki-mvp-0.6.0.zip`。Windows 解压后双击 `install.cmd`；macOS 解压后在终端运行 `bash install.sh`。下面“使用”一节介绍完整参数。

## 前提

- Windows 10/11 或 macOS。
- 已安装 DSH 桌面端并完成登录。
- 如果 DSH 使用 `deepseek-account`，必须完成 DeepSeek 账号登录；如果使用 API Key，Key 必须已经保存在 DSH 中。安装器会读取 desktop profile 的 provider / model 并写进 Lexi 的 headless profile。
- 已安装 Obsidian；macOS 还需用 Obsidian 打开新库。
- 能联网（安装 Lexi 的 Python 依赖、安装 `dsh-obsidian` 插件；如果缺少所需 Python，还需要下载 Python）。
- **Windows 运行前先关闭 Obsidian 和 DSH**：安装器会修改两者配置并在结束后重新打开它们。macOS 的 `install.sh` 不会修改 DSH/Obsidian 配置，不需要关闭它们。

## 使用

### Windows

解压整个文件夹后，双击 `install.cmd`；或者在 PowerShell 中运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

默认把库创建在 `文档\LLMWiki`。如果要指定其他位置：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -VaultPath "D:\LLMWiki"
```

常用参数：

| 参数 | 作用 |
| --- | --- |
| `-VaultPath` | 指定新库的路径；目标目录必须不存在或为空 |
| `-NoLaunch` | 只完成部署，不自动打开 Obsidian、DSH 和 Lexi |
| `-NoShortcut` | 不创建桌面上的 Lexi 快捷方式 |

### macOS

解压整个文件夹，在终端中运行：

```bash
bash install.sh
```

默认把库安装到 `~/Documents/LLMWiki`；也可以把目标目录作为第一个参数：

```bash
bash install.sh "/path/to/LLMWiki"
```

安装完成后启动：

```bash
bash "$HOME/Documents/LLMWiki/lexi.sh"
```

macOS 脚本要求已有的 Python 3.12+（会依次尝试 `python3`、`python3.14`、`python3.13`、`python3.12`），并在库内创建 `.llmwiki/venv`。

## 脚本会完成

### Windows 安装器

1. 检查 DSH 登录状态、desktop profile 和 Obsidian；如果桌面端使用 `deepseek-account`，会确认凭据存储中确实存在 DeepSeek 账号授权，而不是只检查文件存在。
2. 找到 Python 3.14+；如果找不到并且系统有 winget，则尝试安装 Python 3.14。
3. 复制 `payload/` 中的干净模板到目标路径；不会复制本机已有库中的个人资料。
4. 创建 `.llmwiki/venv`，安装固定版本的 `customtkinter`、`tkinterdnd2`、`Pillow`。
5. 运行 `tools/dsh_sync.py init`，把 DSH 归档基线设为当前时间。
6. 从 DSH desktop profile 的 `cordis.patch.yml` 读取 `agent-default-model`，把同一个 provider / model / reasoningEffort 写入新建的 headless profile `llmwiki`。如果桌面端配置缺失，才回退到 `deepseek-account` / `deepseek-flash` / `high`。它不会覆盖你已经存在的 `headless` profile。
7. 在 DSH desktop profile 安装 `dsh-obsidian@1.0.0`，写入 `vaultPath`；如已有 `obsidian` 配置会更新路径并保留备份。
8. 把新库注册到 Obsidian 配置并设为当前库。
9. 备份修改过的 DSH、Obsidian 配置到 `<库>\.llmwiki\install-backups\<时间>\`。
10. 创建桌面快捷方式 `Lexi.lnk`，指向库内的虚拟环境；默认打开 Obsidian、DSH 和 Lexi。

### macOS 的 install.sh

1. 找到 Python 3.12+，复制 `payload/` 模板到目标目录（不会覆盖已有用户文件）。
2. 创建 `.llmwiki/venv`，安装 `requirements.txt` 中的依赖，并尝试安装 PDF / Office / OCR 抽取依赖（安装失败不影响核心功能）。
3. 运行 `tools/dsh_sync.py init` 初始化 DSH 归档基线，并生成可执行的 `lexi.sh` 启动脚本。

macOS 的 `install.sh` **不会**自动注册 Obsidian 库、修改 DSH profile 或安装 `dsh-obsidian` 插件；这些仍按 DSH/Obsidian 的 macOS 方式配置（也可参阅根目录 `AGENTS.md` 的说明）。

## 自更新

Lexi 0.5.0 起，打开右下角 `设置` → `自更新`：

1. 点击后读取 GitHub 的最新 Release，与当前版本比较。
2. 有新版本时按钮会变成 `更新到 vX.Y.Z`；再次点击才会下载并安装。
3. 下载后先校验 Release 公布的 SHA-256，再备份现有 `tools\` 到 `<库>\.llmwiki\update-backups\<时间>\`，只替换 `tools\` 下的代码和资源，最后提示重启 Lexi。
4. 如果复制或语法校验失败会从备份回滚。更新不会修改 `sources\`、`wiki\`、`.obsidian\`、`prompts\`、`templates\`、`AGENTS.md` 或个人状态。

也可以从命令行运行：

```powershell
.\.llmwiki\venv\Scripts\python.exe tools\lexi_update.py --check
.\.llmwiki\venv\Scripts\python.exe tools\lexi_update.py --apply
```

0.3.0–0.4.1 的 `检查更新` 在旧窗口右下角，可以直接更新到 0.6.0；0.5.0 起在“设置 → 自更新”。0.2.2 及更早的库没有这个按钮，需要按旧方式手动更新一次到最新版；完整步骤见 [CHANGELOG 升级指南](CHANGELOG.md)。之后就可以在 Lexi 内一键更新。

## 整理任务可观测与回滚

Lexi 0.5.0 把界面改成页面状态机：**首页 → 运行中 → 结果 → 首页**，`选择模型`、`历史`、`设置` 是独立页面。整理过程支持取消、自动回滚、智能重试：

1. 开始整理后，“运行中”页显示当前阶段、已选模型、耗时、尝试次数、思考轮数、工具调用次数和已上报 token 用量。
2. 点击“取消整理”会终止 DSH headless 进程树，并自动把 `wiki/`、`state.json`、`dsh_state.json` 和 `lexi_last_run.json` 恢复到任务开始前的快照。
3. 临时网络/限流错误会自动退避重试（最多 3 次）；模型已返回但 lint / 来源台账未通过时，先回滚并带上具体错误反馈让同一模型修复重试一次。认证失败、额度耗尽、模型不存在或用户取消不重试。
4. 整理失败、超时或校验未通过会保留/回滚到任务开始前；`sources/` 中新加入的原始文件保留，不会被删除。
5. 结果页有“重试上一次”和“任务日志”；最近 30 次任务摘要在“历史”页，保存在 `.llmwiki/job_history.jsonl`。

## 整理模型选择

- 首次点开始整理时如果还没选择模型，Lexi 会打开“选择整理模型”页；**不会自动替你选**。
- 列表来自 DSH 运行时实际注册的模型（DeepSeek 账号、Token Plan 等按来源分组显示）。不写死模型名，只读当前目录。
- DSH 刚启动/更新时模型目录可能尚未加载完：Lexi 会自动重试 2 次并等待列表稳定；读取失败时保留上次的模型目录缓存，仍可看到上次的模型。
- 选中后保存到 `.llmwiki/lexi_config.json` 的 `model_selection`：provider、model、默认思考档位和显示名，**不含任何凭据**。重启继续沿用，只有你手动再选才改变。
- 上次选的模型不在当前目录时，首页显示“当前不可用”，不会悄悄换模型或删除记录；打开列表重新选即可。
- 模型名右侧小箭头 `⌄` 是入口。每行显示模型来源和默认思考档位；仅一个模型带 `（推荐）`，鼠标悬停在该标记上会显示推荐理由。
- 推荐按当前待整理来源数量、字数/文件大小、图片和 lint 状态估算轻量/中等/繁重后给出；建议会随任务变化，但不会改你已保存的模型。当前是保守规则版，后续会用质量回归集校准。
- 成功整理后，“结果”页的 `查看本次知识地图` 会比较任务前后的 wiki 页面和双链：白色为新增页面、浅灰为更新、暗灰为相邻已有页面，亮线为新增双链。它在 `.llmwiki/knowledge-maps/` 保存 JSON，不写进 wiki 本身，也不是 AI 的思考过程。

## 管理员权限

管理员提权只适用于 Windows；macOS 不需要也不能用 Windows UAC。

部分 Windows 电脑上，Lexi 需要以管理员身份运行才能读取 DSH 保存的 API Key / 登录凭据；普通权限下整理会报 `AUTH: Authentication Fails`、`API key: **** is invalid` 或 401，并自动回滚。

- Lexi 0.5.2 起，以普通权限启动会弹出“需要管理员权限”窗口；点 `以管理员身份重启` 会触发 Windows UAC。选择“是”后 Lexi 会以管理员权限重新打开，模型选择和知识库保持不变。
- Lexi 0.5.3 起会记住这个选择：第一次成功点 `以管理员身份重启` 后，以后每次普通权限启动会直接请求 Windows UAC，不再弹出 Lexi 的中间选择窗口。Windows 仍会在每次提权时显示 UAC，请点“是”。
- 设置页 → `运行权限` 会显示当前是否管理员，并可再次点 `申请管理员权限`。
- 设置页的 `以后启动自动申请管理员权限（直接弹 Windows UAC）` 复选框可随时关闭/重新开启自动申请；关闭后下次启动恢复为先弹 Lexi 的询问窗口。`admin_auto_elevate` 保存在 `.llmwiki/lexi_config.json`，不影响模型选择。
- 如果普通权限下本来可以正常使用，可在弹窗点“暂不”；但再次出现凭据认证失败时，结果页上方会再次弹出该申请窗口。
- 申请管理员权限只重新启动 Lexi（同一个 Python 解释器、同一个 `tools/dsh_wiki_button.py`），不修改 DSH profile，不读取或复制任何凭据。

## 自检

Windows 安装包带有只读的 `doctor.cmd` / `doctor.ps1`，可以在安装后或出错后运行。默认只检查本地配置，不调用模型：

```powershell
.\doctor.cmd
.\doctor.cmd -VaultPath "D:\LLMWiki"
```

macOS 可直接运行：

```bash
.llmwiki/venv/bin/python tools/doctor.py
```

它会检查：

- 运行环境（Windows 10/11 或 macOS；Windows 安装器需要 Python 3.14+，macOS `install.sh` 查找 Python 3.12+）；
- DSH / Obsidian 安装、DSH 版本、凭据文件；
- Lexi 已选整理模型（`.llmwiki/lexi_config.json`）以及运行时模型覆盖是否可用；未选择时会提示首次先选模型；
- DeepSeek 账号授权或 API Key 是否看起来存在；
- DSH 当前 headless 组合是否禁用了存储凭据，以及库内 Lexi 是否带有兼容层；
- 桌面端在“模型”设置里添加的 provider 配置（如 `llm-pi-ai` 的 qwen / 自定义网关）是否会被 Lexi 继承；
- `dsh-obsidian` 插件、bundle 和 `vaultPath`；
- Obsidian 库注册；
- 库模板文件、DSH 归档基线；
- `Lexi.lnk` 的目标和参数、Lexi Python 及依赖；
- `tools/llmwiki.py lint`。

要真正验证模型认证，加 `-ProbeModel`。它会通过 DSH headless 发送一个极小的 `READY` 请求，确认账号、provider 和模型线路可用：

```powershell
.\doctor.cmd -VaultPath "D:\LLMWiki" -ProbeModel
```

自检脚本只读取和报告，不会修改配置、不会修复问题。对发现的问题按“修复建议”处理即可。带 `-ProbeModel` 时，如果检测到 DSH 新版默认禁用存储凭据、桌面端有需要继承的模型 provider 配置，或你在 Lexi 中选了固定模型，会像 Lexi 一样用临时 overlay 恢复并用已选模型做测试。

## DSH 版本兼容

DSH 从 `0.2.1-alpha.2` 起，随附的 `headless` 组合默认禁用已保存凭据（`credentials`、`authorization`、`deepseek-account` 等行设为 `disabled: true`）。旧 LLM Wiki profile 在这类版本的第一次模型调用会报 `ACCOUNT_SIGN_IN_REQUIRED`，即使桌面端已经登录。

另一个常见问题：桌面端在“模型”设置里使用 qwen 等 pi-ai 提供方时，这些路由（`providers` 字典、自定义网关、DeepSeek API 路由等）只保存在桌面 profile 的 `cordis.patch.yml` 里。只把 provider 名字复制给 headless 会报：

```text
NO_ADAPTER: no adapter registered for provider "qwen-token-plan-cn"
```

Lexi 0.2.1 起恢复存储认证，Lexi 0.2.2 起还会把 LLM adapter 配置继承给 headless；Lexi 0.5.0 起 `agent-default-model` 由用户在 Lexi 里选择并保存的整理模型覆盖。它采用**按当前实际组合探测**的方式，而不是写死版本号：

1. 每次调用 headless 前先执行 `--dump-config`；
2. 如果发现存储认证相关的插件被禁用，恢复 `credentials` / `authorization` / `deepseek-account` 等被禁用的行；
3. 只在本次调用追加 DSH 官方的 `--patch <overlay>`，重新启用被禁用的认证插件；
4. 继承桌面端 `cordis.patch.yml` 中 `llm-pi-ai`（含 qwen / 自定义 provider 字典）、`llm-deepseek` 等 LLM adapter 配置，不继承 UI 设置，也不复制凭据值；并用已选整理模型覆盖 `agent-default-model`；
5. 不改 DSH profile，不读取或复制凭据，也不影响其他 DSH 会话。

在 DSH `0.2.0-rc.2`（无需 overlay）和 `0.3.0-rc.5`（实际使用 overlay）上验证过。若未来 DSH 再次改动认证插件名称或机制，需要更新 `tools/dsh_compat.py`。

## 仍然需要手动做的一点

**DSH 的“工作区”目前没有自动创建。** 安装后 `dsh-obsidian` 已经可以访问这个库（`vaultWorkspaceOnly` 为 `false`），但如果你的 DSH 需要先选一个工作区/文件夹，第一次打开 DSH 时在界面里选择新库目录即可。之后就能直接让 agent 读写这个库。

## 限制与说明

- 正式支持 Windows 10/11 与 macOS；Linux 虽在平台适配层中有部分分支，但暂未提供正式安装脚本，也未作为支持平台验证。
- 安装器会从 desktop profile 的 `cordis.patch.yml` 读取 `agent-default-model` 写入新库的初始 headless profile；只有这一步找不到时，才回退到 `deepseek-account` / `deepseek-flash` / `reasoningEffort: high`。Lexi 0.5.0 起改为让用户在界面选择并保存整理模型，运行时用 overlay 覆盖（不改 DSH profile）；LLM provider 字典仍从桌面配置继承。
- 安装过程会运行 `dsh --profile llmwiki --dump-config` 等本地初始化检查，但不会发起模型请求；真正的 headless 模型调用发生在第一次用 Lexi 整理时，或用 `doctor.cmd -ProbeModel` 做端到端检查时。
- Obsidian 的自动打开是尽量自动完成；如果它没有自动切换到新库，在 Obsidian 中用“打开文件夹作为仓库”选择库目录即可，库已经完成注册。
- 本机测试环境是 DSH `0.2.0-rc.2` 和 `0.3.0-rc.5`、Obsidian `1.15.1`、Python `3.14.6`。DSH 未来更新后插件命令或 profile 格式仍可能变化。
- 安装过程中会联网；离线时会失败并给出错误。
- 安装器不会修改或复制 DSH 登录凭据；doctor 只检查凭据记录名和授权状态，不输出 token。Lexi 兼容层调用的是 DSH 自己的已登录账号。
- Lexi 的兼容层只恢复 DSH 当前实际组合里被禁用的存储认证插件，并继承桌面 profile 中已知的 LLM adapter 配置；如果未来 DSH 再次改变认证方式或 adapter 名称，需要更新 `tools/dsh_compat.py`。只在桌面端单独安装、headless base 没有的第三方 adapter 插件，仍需单独适配。
- 如果安装中途失败，目标库可能只写入了部分文件；请查看错误输出。重新安装前需要先处理这个目录。
- DSH 工作区不是由插件创建的；`dsh-obsidian` 只负责让 agent 访问本地笔记库。
- 自更新需要在 Lexi 中点击触发并联网，没有静默的自动更新；也还没有卸载器或代码签名。
- 这个安装包面向**新环境**。Windows 安装时，如果这台机器的 DSH desktop profile 已经配置了 `dsh-obsidian`，或桌面已经有 `Lexi` 快捷方式，按默认参数运行会切换 DSH 的库绑定并覆盖快捷方式（原配置会备份）。不建议直接在一台已经在用的工作机器上按默认参数运行；请用新电脑、虚拟机或新的 Windows 用户测试。macOS 的 `install.sh` 不会修改 DSH/Obsidian 配置。

## 安装包里的文件

```text
llmwiki-mvp/
├── install.cmd          # 双击安装入口
├── install.ps1          # PowerShell 启动器：找 Python、建快捷方式、启动应用
├── install.sh           # macOS 安装入口（bash install.sh）
├── bootstrap.py         # 实际安装逻辑
├── doctor.cmd           # 双击自检入口
├── doctor.ps1           # 自检启动器
├── README.md            # 本文件
├── .gitignore           # 不提交构建产物和缓存
├── CHANGELOG.md         # 变更记录
├── LICENSE              # Apache License 2.0
├── NOTICE               # 上游与方法来源的归属声明
├── tests/               # 兼容层、更新与版本同步的单元测试
├── .github/workflows/   # GitHub Actions CI
├── VERSION
└── payload/             # 干净的 Obsidian 库模板
    ├── README.md
    ├── AGENTS.md
    ├── CLAUDE.md
    ├── prompts/
    ├── templates/
    ├── tools/
    ├── requirements.txt
    ├── .obsidian/
    ├── .llmwiki/
    ├── sources/
    └── wiki/
```

`payload/` 里的 `sources/` 和 `wiki/` 是干净的初始状态，不包含个人知识。

## 安装后验证

打开 Obsidian 新库并运行 Lexi 之前，可以先检查：

1. `<库>\.llmwiki\install-summary.json` 是否生成。
2. 用虚拟环境的 Python 运行：

   ```powershell
   .\.llmwiki\venv\Scripts\python.exe tools\llmwiki.py lint
   ```

3. 用 `dsh --profile llmwiki --dump-config` 检查 headless profile（需要 DSH CLI 在 PATH 中，或使用安装好的路径）。
4. 在 DSH 里问 agent：“列出这个 Obsidian 库里有哪些 Markdown 文件”来确认 `dsh-obsidian` 工具可用。

第一次真正执行自动整理时，Lexi 会使用已登录的 DSH 账号运行 headless 整理；不会再配置或复制任何账号信息。

## 开发与测试

测试不需要 DSH 或网络，覆盖认证/ provider overlay 生成、模型目录归一化与推荐、选择持久化、重试分类、知识地图、更新包校验备份回滚和版本同步：

```powershell
python -m unittest discover -s tests -v
```

GitHub Actions 目前只在 Windows + Python 3.14 上运行测试；macOS 的路径、锁和安装脚本由 `tools/lexi_platform.py` 适配，尚未配置 macOS CI runner。

### 知识质量回归集

`payload/tools/quality_cases.json` 是一组合成的公开测试资料（不含个人内容），`lexi_quality.py` 会对生成的 `wiki/` 做机械检查：必须出现的关键词、禁止出现的答非所问词、最少脚注数、最少页面数和 frontmatter 页面数。例如：

```powershell
python tools/lexi_quality.py --wiki <评测库>/wiki --json
```

这些用例还没有自动调用模型：CI 只运行数据集完整性与评分逻辑的单元测试，不花模型额度。语义质量（脚注是否真的支撑主张、是否遗漏限制、是否过度概括）仍由评审模型或人工复核；模型横评需要另外在隔离库中执行。

## 许可与致谢

本项目采用 [Apache License 2.0](LICENSE)。它遵循 [lucasastorian/llmwiki](https://github.com/lucasastorian/llmwiki) 的方法，是独立的 Windows/macOS MVP 实现，并非上游官方发行版；归属声明见 [NOTICE](NOTICE)，变更记录见 [CHANGELOG.md](CHANGELOG.md)。
