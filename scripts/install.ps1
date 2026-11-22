<#
.SYNOPSIS
    安装「国产桌面 AI 桥接器」的 DeepSeek Harness 技能到本机。

.DESCRIPTION
    把仓库里的 skill/cn-desktop-bridge 复制到 DSH 技能目录（默认 ~\.dsh\skills），
    安装后无需重启 DSH，直接在对话里描述任务即可使用。

    只写当前用户目录，不需要管理员权限，不联网。

.PARAMETER SkillsRoot
    技能根目录，默认 $env:DSH_HOME\skills，未设置 DSH_HOME 时用 %USERPROFILE%\.dsh\skills。

.PARAMETER Force
    目标已存在时直接覆盖（默认也是覆盖，但会先打印提示）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install.ps1

.EXAMPLE
    pwsh scripts\install.ps1 -SkillsRoot D:\dsh\skills
#>
[CmdletBinding()]
param(
    [string]$SkillsRoot = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$AppName = "cn-desktop-bridge"

function Write-Step($text) { Write-Host "  $text" }
function Write-Ok($text) { Write-Host "  [OK] $text" -ForegroundColor Green }
function Write-Warn($text) { Write-Host "  [!!] $text" -ForegroundColor Yellow }

$repoRoot = Split-Path -Parent $PSScriptRoot
$sourceDir = Join-Path $repoRoot "skill\$AppName"
if (-not (Test-Path -LiteralPath (Join-Path $sourceDir "SKILL.md"))) {
    throw "没有找到技能源目录：$sourceDir（请在仓库目录里执行本脚本）"
}

if ($SkillsRoot -and $SkillsRoot.Trim()) {
    $skillsDir = $SkillsRoot
} elseif ($env:DSH_HOME -and $env:DSH_HOME.Trim()) {
    $skillsDir = Join-Path $env:DSH_HOME "skills"
} else {
    $skillsDir = Join-Path $env:USERPROFILE ".dsh\skills"
}

$targetDir = Join-Path $skillsDir $AppName

Write-Host ""
Write-Host "安装国产桌面 AI 桥接器技能" -ForegroundColor Cyan
Write-Step "源目录  ：$sourceDir"
Write-Step "目标目录：$targetDir"

if (Test-Path -LiteralPath $targetDir) {
    if (-not $Force) {
        Write-Warn "目标已存在，将覆盖旧版本（配置和目标登记不受影响）"
    }
    Remove-Item -LiteralPath $targetDir -Recurse -Force
}

New-Item -ItemType Directory -Path $skillsDir -Force | Out-Null
Copy-Item -LiteralPath $sourceDir -Destination $targetDir -Recurse -Force
if (-not (Test-Path -LiteralPath (Join-Path $targetDir "SKILL.md"))) {
    throw "复制失败：$targetDir 里没有 SKILL.md"
}
Write-Ok "技能已安装"

$client = Join-Path $targetDir "scripts\bridge.py"
Write-Ok "客户端脚本：$client"

# 检查 Python（客户端是纯标准库脚本，需要本机有 Python 3.6+）
$python = $null
foreach ($candidate in @("python", "python3", "py")) {
    $command = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($command) { $python = $command.Source; break }
}
if ($python) {
    try {
        $versionText = & $python -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
        Write-Ok "Python：$python（$versionText）"
        if ([version]$versionText -lt [version]"3.6") {
            Write-Warn "Python 版本低于 3.6，客户端可能无法运行"
        }
    } catch {
        Write-Warn "检测到 $python，但执行失败：$_"
    }
} else {
    Write-Warn "没有找到 python，客户端脚本无法运行；请安装 Python 3.6+ 并加入 PATH"
}

Write-Host ""
Write-Host "下一步：" -ForegroundColor Cyan
Write-Host "  1) 在目标机上启动桥接服务（双击桌面图标），窗口里会显示局域网地址"
Write-Host "  2) 登记目标机："
Write-Host "       python `"$client`" targets add uos1 http://<目标IP>:8767"
Write-Host "  3) 自检与探测："
Write-Host "       python `"$client`" selfcheck"
Write-Host "       python `"$client`" probe"
Write-Host ""
Write-Host "  不知道目标 IP 时：python `"$client`" discover"
Write-Host "  卸载技能：powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1"
Write-Host ""
