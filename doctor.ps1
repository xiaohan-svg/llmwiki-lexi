#requires -Version 5.0
<#
LLM Wiki + Lexi 部署自检启动脚本。

示例：
  .\doctor.ps1
  .\doctor.ps1 -VaultPath "D:\LLMWiki"
  .\doctor.ps1 -VaultPath "D:\LLMWiki" -ProbeModel
#>
[CmdletBinding()]
param(
    [string]$VaultPath = "",
    [switch]$ProbeModel,
    [string]$DshHome = "",
    [string]$ObsidianConfig = ""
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
        Write-Host "找不到 Python 3.14+ 来运行自检。" -ForegroundColor Red
        Write-Host "请先运行 install.cmd 安装环境，或安装 Python 3.14 后重试。"
        exit 1
    }

    $doctor = Join-Path $PSScriptRoot "payload\tools\doctor.py"
    if (-not (Test-Path -LiteralPath $doctor)) {
        $doctor = Join-Path $PSScriptRoot "tools\doctor.py"
    }
    if (-not (Test-Path -LiteralPath $doctor)) {
        Write-Host "找不到 doctor.py。请确认安装包完整。" -ForegroundColor Red
        exit 1
    }

    $doctorArgs = @("-u", $doctor, "--vault", $VaultPath)
    if ($ProbeModel) {
        $doctorArgs += "--probe-model"
    }
    if ($DshHome) {
        $doctorArgs += @("--dsh-home", $DshHome)
    }
    if ($ObsidianConfig) {
        $doctorArgs += @("--obsidian-config", $ObsidianConfig)
    }

    & $python @doctorArgs
    exit $LASTEXITCODE
} catch {
    Write-Host ("自检脚本出错：" + $_.Exception.Message) -ForegroundColor Red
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
