# kimi-bridge v2.0 一键启动脚本
# 启动 bridge-core + bridge_api + bridge-mcp-server

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$KimiShellPath = "D:\Program Files\Git\bin\bash.exe"
$DefaultCwd = "C:\Users\lenovo\Documents"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  kimi-bridge v2.0 服务启动器" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# 检查依赖
Write-Host "[检查] Python..." -NoNewline
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    Write-Host " 未找到 py 命令，请安装 Python" -ForegroundColor Red
    exit 1
}
Write-Host " OK" -ForegroundColor Green

Write-Host "[检查] Node.js..." -NoNewline
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    Write-Host " 未找到 node，Gateway 功能不可用" -ForegroundColor Yellow
} else {
    Write-Host " OK" -ForegroundColor Green
}

Write-Host "[检查] kimi CLI..." -NoNewline
$kimiPath = Join-Path $env:USERPROFILE ".kimi-code\bin\kimi.exe"
if (-not (Test-Path $kimiPath)) {
    Write-Host " 未找到 $kimiPath" -ForegroundColor Yellow
} else {
    Write-Host " OK" -ForegroundColor Green
}

Write-Host ""

# 设置环境变量
$env:KIMI_SHELL_PATH = $KimiShellPath
$env:BRIDGE_API_CORE_ADDR = "127.0.0.1:50051"
$env:BRIDGE_DEFAULT_CWD = $DefaultCwd

Write-Host "环境变量:" -ForegroundColor Cyan
Write-Host "  KIMI_SHELL_PATH = $KimiShellPath"
Write-Host "  BRIDGE_API_CORE_ADDR = 127.0.0.1:50051"
Write-Host "  BRIDGE_DEFAULT_CWD = $DefaultCwd"
Write-Host ""

# 启动 bridge-core
Write-Host "[1/3] 启动 bridge-core (gRPC: 50051)..." -ForegroundColor Cyan
$coreJob = Start-Job -ScriptBlock {
    param($root, $shellPath)
    $env:KIMI_SHELL_PATH = $shellPath
    Set-Location $root
    & py bridge-core/server.py 127.0.0.1:50051
} -ArgumentList $ProjectRoot, $KimiShellPath
Start-Sleep -Seconds 3

# 启动 bridge_api
Write-Host "[2/3] 启动 bridge_api (HTTP: 8742)..." -ForegroundColor Cyan
$apiJob = Start-Job -ScriptBlock {
    param($root)
    $env:BRIDGE_API_CORE_ADDR = "127.0.0.1:50051"
    Set-Location $root
    & py -m uvicorn bridge_api.main:create_app --factory --host 127.0.0.1 --port 8742
} -ArgumentList $ProjectRoot
Start-Sleep -Seconds 3

# 启动 MCP 服务器
Write-Host "[3/3] 启动 bridge-mcp-server (MCP: 9001)..." -ForegroundColor Cyan
$mcpJob = Start-Job -ScriptBlock {
    param($root, $defaultCwd)
    $env:BRIDGE_DEFAULT_CWD = $defaultCwd
    Set-Location $root
    & py -m uvicorn bridge-mcp-server:app --host 127.0.0.1 --port 9001
} -ArgumentList $ProjectRoot, $DefaultCwd
Start-Sleep -Seconds 3

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host "  所有服务已启动！" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host ""
Write-Host "服务状态:"
Write-Host "  bridge-core      : tcp://127.0.0.1:50051 (真实调度 kimi CLI)"
Write-Host "  bridge_api       : http://127.0.0.1:8742   (HTTP API)"
Write-Host "  bridge-mcp-server: http://127.0.0.1:9001/mcp (MCP for WorkBuddy)"
Write-Host ""
Write-Host "WorkBuddy MCP 配置已写入:"
Write-Host "  C:\Users\lenovo\.workbuddy\connectors\9c3aa9ee-6510-4972-8713-d15ed2202415\mcp.json"
Write-Host ""
Write-Host "使用说明:"
Write-Host "  1. 重启 WorkBuddy 桌面应用"
Write-Host "  2. 在 QQ 里给 WorkBuddy 发消息"
Write-Host "  3. 示例: '在 C:/Users/lenovo/Documents 创建一个 hello.txt，内容为 hello world'"
Write-Host ""
Write-Host "按 Ctrl+C 停止所有服务..."
Write-Host ""

# 持续输出日志
try {
    while ($true) {
        $coreLogs = Receive-Job -Job $coreJob
        $apiLogs = Receive-Job -Job $apiJob
        $mcpLogs = Receive-Job -Job $mcpJob

        if ($coreLogs) { Write-Host "[core] $coreLogs" -ForegroundColor DarkGray }
        if ($apiLogs) { Write-Host "[api ] $apiLogs" -ForegroundColor DarkGray }
        if ($mcpLogs) { Write-Host "[mcp ] $mcpLogs" -ForegroundColor DarkGray }

        # 检查是否有服务异常退出
        if ($coreJob.State -eq 'Failed') {
            Write-Host "[警告] bridge-core 异常退出" -ForegroundColor Red
        }
        if ($apiJob.State -eq 'Failed') {
            Write-Host "[警告] bridge_api 异常退出" -ForegroundColor Red
        }
        if ($mcpJob.State -eq 'Failed') {
            Write-Host "[警告] bridge-mcp-server 异常退出" -ForegroundColor Red
        }

        Start-Sleep -Milliseconds 500
    }
} finally {
    Write-Host ""
    Write-Host "正在停止所有服务..." -ForegroundColor Yellow
    Stop-Job -Job $coreJob, $apiJob, $mcpJob -ErrorAction SilentlyContinue
    Remove-Job -Job $coreJob, $apiJob, $mcpJob -ErrorAction SilentlyContinue
    Write-Host "已清理。" -ForegroundColor Green
}
