#requires -Version 5.0
<#
LLM Wiki + Lexi MVP 安装脚本（Windows）。

使用前提：
  - 已安装并登录 DSH 桌面端；
  - 已安装 Obsidian；
  - 建议先关闭 Obsidian 和 DSH，脚本完成后会重新打开它们。

示例：
  .\install.ps1
  .\install.ps1 -VaultPath "D:\LLMWiki"
  .\install.ps1 -NoLaunch -NoShortcut
#>
[CmdletBinding()]
param(
    [string]$VaultPath = "",
    [switch]$NoLaunch,
    [switch]$NoShortcut,
    [string]$ShortcutDirectory = "",
    [switch]$AllowRunningApps,
    [switch]$SkipDsh,
    [switch]$SkipObsidian
)

$ErrorActionPreference = "Stop"
$oldPythonUtf8 = $env:PYTHONUTF8
$oldPythonIoEncoding = $env:PYTHONIOENCODING

try {
    try {
        $null = & "$env:SystemRoot\System32\chcp.com" 65001
        $OutputEncoding = [System.Text.Encoding]::UTF8
        [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    } catch {
    }
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"

    if (-not $AllowRunningApps) {
        $running = @()
        if (Get-Process -Name "Obsidian" -ErrorAction SilentlyContinue) {
            $running += "Obsidian"
        }
        if (Get-Process -Name "DeepSeek Harness" -ErrorAction SilentlyContinue) {
            $running += "DeepSeek Harness (DSH)"
        }
        if ($running.Count -gt 0) {
            Write-Host "请先关闭以下应用，再重新运行安装脚本：" -ForegroundColor Yellow
            Write-Host ("  " + ($running -join "、"))
            Write-Host "安装程序需要更新 DSH 配置和 Obsidian 库注册，关闭应用可以避免文件冲突。"
            Write-Host "安装完成后，默认会重新打开它们；可用 -NoLaunch 跳过。"
            exit 2
        }
    }

    if (-not $VaultPath) {
        $documents = [Environment]::GetFolderPath("MyDocuments")
        if (-not $documents) {
            $documents = Join-Path $env:USERPROFILE "Documents"
        }
        $VaultPath = Join-Path $documents "LLMWiki"
    }
    $VaultPath = [Environment]::ExpandEnvironmentVariables($VaultPath)
    $VaultPath = [System.IO.Path]::GetFullPath($VaultPath)

    function Get-Python314 {
        $registryPaths = @(
            "HKCU:\Software\Python\PythonCore\3.14\InstallPath",
            "HKLM:\Software\Python\PythonCore\3.14\InstallPath",
            "HKLM:\Software\WOW6432Node\Python\PythonCore\3.14\InstallPath"
        )
        foreach ($registryPath in $registryPaths) {
            try {
                if (Test-Path -LiteralPath $registryPath) {
                    $item = Get-ItemProperty -LiteralPath $registryPath -ErrorAction Stop
                    if ($item.ExecutablePath -and (Test-Path -LiteralPath $item.ExecutablePath)) {
                        return $item.ExecutablePath
                    }
                }
            } catch {
            }
        }

        $candidates = @(
            (Join-Path $env:LOCALAPPDATA "Python\bin\python.exe"),
            (Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"),
            (Join-Path $env:LOCALAPPDATA "Programs\Python\Python314-64\python.exe"),
            (Join-Path $env:ProgramFiles "Python314\python.exe"),
            "C:\Python314\python.exe"
        )
        foreach ($candidate in $candidates) {
            if ($candidate -and (Test-Path -LiteralPath $candidate)) {
                return $candidate
            }
        }

        $launcher = Get-Command "py.exe" -ErrorAction SilentlyContinue
        if ($launcher) {
            try {
                $output = & $launcher.Source -3.14 -c "import sys; print(sys.executable)" 2>$null
                if ($output) {
                    $exe = ($output | Select-Object -First 1).ToString().Trim()
                    if ($exe -and (Test-Path -LiteralPath $exe)) {
                        return $exe
                    }
                }
            } catch {
            }
        }

        foreach ($name in @("python.exe", "python")) {
            $command = Get-Command $name -ErrorAction SilentlyContinue
            if (-not $command) {
                continue
            }
            try {
                $version = & $command.Source -c "import sys; print('{}.{}'.format(*sys.version_info[:2]))" 2>$null
                if ($version -notmatch "^3\.(14|15|16)\b") {
                    continue
                }
                $output = & $command.Source -c "import sys; print(sys.executable)" 2>$null
                if ($output) {
                    $exe = ($output | Select-Object -First 1).ToString().Trim()
                    if ($exe -and (Test-Path -LiteralPath $exe)) {
                        return $exe
                    }
                }
            } catch {
            }
        }
        return $null
    }

    $python = Get-Python314
    if (-not $python) {
        Write-Host "未找到 Python 3.14+，正在尝试用 winget 安装 Python 3.14（需要联网，可能需要几分钟）..." -ForegroundColor Yellow
        $winget = Get-Command "winget" -ErrorAction SilentlyContinue
        if (-not $winget) {
            Write-Host "找不到 winget。请先从 https://www.python.org/downloads/ 安装 Python 3.14 或更高版本，然后重新运行。" -ForegroundColor Red
            exit 1
        }
        & $winget.Source install --id Python.Python.3.14 --exact --source winget --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity
        if ($LASTEXITCODE -ne 0) {
            Write-Host "winget 安装 Python 失败。请手动安装 Python 3.14+ 后重试。" -ForegroundColor Red
            exit 1
        }
        Start-Sleep -Seconds 2
        $python = Get-Python314
        if (-not $python) {
            Write-Host "Python 安装后仍未找到 python.exe。请重新打开终端，或手动确认 Python 安装路径后重试。" -ForegroundColor Red
            exit 1
        }
    }

    Write-Host "使用 Python：$python"
    $bootstrap = Join-Path $PSScriptRoot "bootstrap.py"
    $payload = Join-Path $PSScriptRoot "payload"
    if (-not (Test-Path -LiteralPath $bootstrap)) {
        Write-Host "找不到 bootstrap.py：$bootstrap" -ForegroundColor Red
        exit 1
    }
    if (-not (Test-Path -LiteralPath $payload)) {
        Write-Host "找不到 payload 目录：$payload" -ForegroundColor Red
        exit 1
    }

    $pythonArgs = @("-u", $bootstrap, "--payload", $payload, "--vault", $VaultPath)
    if ($SkipDsh) {
        $pythonArgs += "--skip-dsh"
    }
    if ($SkipObsidian) {
        $pythonArgs += "--skip-obsidian"
    }

    & $python @pythonArgs
    $bootstrapExit = $LASTEXITCODE
    if ($bootstrapExit -ne 0) {
        Write-Host "安装未完成（退出码 $bootstrapExit）。" -ForegroundColor Red
        exit $bootstrapExit
    }

    $summaryPath = Join-Path $VaultPath ".llmwiki\install-summary.json"
    $summary = $null
    if (Test-Path -LiteralPath $summaryPath) {
        $summary = Get-Content -LiteralPath $summaryPath -Raw -Encoding UTF8 | ConvertFrom-Json
    }

    $shortcutPath = $null
    if (-not $NoShortcut) {
        $desktop = $ShortcutDirectory
        if (-not $desktop) {
            $desktop = [Environment]::GetFolderPath("Desktop")
        }
        if (-not $desktop) {
            Write-Host "找不到桌面目录，跳过快捷方式创建。" -ForegroundColor Yellow
        } else {
            New-Item -ItemType Directory -Path $desktop -Force | Out-Null
            $localApp = Join-Path $env:LOCALAPPDATA "Lexi"
            $iconSource = Join-Path $VaultPath "tools\assets\lexi\lexi-icon.ico"
            $iconTarget = Join-Path $localApp "lexi.ico"
            if (Test-Path -LiteralPath $iconSource) {
                New-Item -ItemType Directory -Path $localApp -Force | Out-Null
                Copy-Item -LiteralPath $iconSource -Destination $iconTarget -Force
            }
            $pythonw = Join-Path $VaultPath ".llmwiki\venv\Scripts\pythonw.exe"
            $script = Join-Path $VaultPath "tools\dsh_wiki_button.py"
            $shortcutPath = Join-Path $desktop "Lexi.lnk"
            if (-not (Test-Path -LiteralPath $pythonw)) {
                Write-Host "找不到 Lexi 的 pythonw.exe：$pythonw" -ForegroundColor Yellow
            } else {
                $shell = New-Object -ComObject WScript.Shell
                $shortcut = $shell.CreateShortcut($shortcutPath)
                $shortcut.TargetPath = $pythonw
                $shortcut.Arguments = '"' + $script + '"'
                $shortcut.WorkingDirectory = $VaultPath
                $shortcut.Description = "Lexi — 把 DSH 对话与文件编译进 Obsidian 知识库"
                if (Test-Path -LiteralPath $iconTarget) {
                    $shortcut.IconLocation = "$iconTarget,0"
                }
                $shortcut.Save()
                Write-Host "Lexi 快捷方式已创建：$shortcutPath"
            }
        }
    }

    if (-not $NoLaunch) {
        if ($summary -and $summary.obsidian_exe -and (Test-Path -LiteralPath $summary.obsidian_exe)) {
            Start-Process -FilePath $summary.obsidian_exe -ArgumentList ('"' + $VaultPath + '"')
        }
        if ($summary -and $summary.dsh_exe -and (Test-Path -LiteralPath $summary.dsh_exe)) {
            Start-Process -FilePath $summary.dsh_exe
        }
        if ($shortcutPath -and (Test-Path -LiteralPath $shortcutPath)) {
            Start-Process -FilePath $shortcutPath
        } else {
            $launchPythonw = Join-Path $VaultPath ".llmwiki\venv\Scripts\pythonw.exe"
            $launchScript = Join-Path $VaultPath "tools\dsh_wiki_button.py"
            if (Test-Path -LiteralPath $launchPythonw) {
                Start-Process -FilePath $launchPythonw -ArgumentList ('"' + $launchScript + '"') -WorkingDirectory $VaultPath
            }
        }
    }

    Write-Host ""
    Write-Host "安装完成。" -ForegroundColor Green
    Write-Host "库目录：$VaultPath"
    if ($shortcutPath) {
        Write-Host "桌面快捷方式：$shortcutPath"
    }
    Write-Host "如果 DSH 里还没有这个库的工作区，请在 DSH 中选择该目录后使用；dsh-obsidian 已经设置为可访问这个库。"
    $doctorCmd = Join-Path $PSScriptRoot "doctor.cmd"
    if (Test-Path -LiteralPath $doctorCmd) {
        Write-Host ('完整自检可运行："' + $doctorCmd + '" -VaultPath "' + $VaultPath + '" -ProbeModel')
    }
    exit 0
} catch {
    Write-Host ("安装脚本出错：" + $_.Exception.Message) -ForegroundColor Red
    exit 1
} finally {
    if ($null -eq $oldPythonUtf8) {
        Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    } else {
        $env:PYTHONUTF8 = $oldPythonUtf8
    }
    if ($null -eq $oldPythonIoEncoding) {
        Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
    } else {
        $env:PYTHONIOENCODING = $oldPythonIoEncoding
    }
}
