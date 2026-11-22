<#
.SYNOPSIS
    卸载本机的「国产桌面 AI 桥接器」技能。

.PARAMETER SkillsRoot
    技能根目录，默认 $env:DSH_HOME\skills 或 %USERPROFILE%\.dsh\skills。

.PARAMETER Force
    不询问，直接删除。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1
#>
[CmdletBinding()]
param(
    [string]$SkillsRoot = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$AppName = "cn-desktop-bridge"

if ($SkillsRoot -and $SkillsRoot.Trim()) {
    $skillsDir = $SkillsRoot
} elseif ($env:DSH_HOME -and $env:DSH_HOME.Trim()) {
    $skillsDir = Join-Path $env:DSH_HOME "skills"
} else {
    $skillsDir = Join-Path $env:USERPROFILE ".dsh\skills"
}

$targetDir = Join-Path $skillsDir $AppName
if (-not (Test-Path -LiteralPath $targetDir)) {
    Write-Host "没有找到已安装的技能：$targetDir" -ForegroundColor Yellow
    exit 0
}

if (-not $Force) {
    $answer = Read-Host "确认删除 $targetDir ？(y/N)"
    if ($answer -notmatch '^[yY]') {
        Write-Host "已取消。"
        exit 0
    }
}

Remove-Item -LiteralPath $targetDir -Recurse -Force
Write-Host "已删除：$targetDir" -ForegroundColor Green
Write-Host ""
Write-Host "说明："
Write-Host "  - 客户端登记过的目标机信息在 %APPDATA%\cn-desktop-bridge\targets.json，本次未删除"
Write-Host "  - 目标机上的桥接服务不受影响，需要用目标机上的 uninstall.sh 处理"
