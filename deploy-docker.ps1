$ErrorActionPreference = "Continue"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RootDir

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "[ERROR] 未检测到 docker 命令，请先安装 Docker Desktop。" -ForegroundColor Red
    exit 1
}

docker version --format "{{.Server.Version}}" *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Docker Desktop 引擎当前未启动！请先启动 Docker Desktop，等待状态变为 Running 后再重新运行此脚本。" -ForegroundColor Red
    exit 1
}

$Port = if ($env:SALTFISH_PORT) { $env:SALTFISH_PORT } else { "8765" }

if (-not (Test-Path "watchlist.yaml") -and (Test-Path "watchlist.example.yaml")) {
    Copy-Item "watchlist.example.yaml" "watchlist.yaml"
    Write-Host "[INFO] 未检测到 watchlist.yaml，已从 watchlist.example.yaml 自动复制生成。" -ForegroundColor Yellow
}

Write-Host "[1/2] 正在构建并后台启动 Saltfish Docker 容器（端口 $Port）..." -ForegroundColor Cyan
docker compose up -d --build
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] docker compose up 失败，请检查上方输出。" -ForegroundColor Red
    exit $LASTEXITCODE
}

Write-Host "[2/2] 等待服务就绪..." -ForegroundColor Cyan
$Ready = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/auth/status" -TimeoutSec 2
        if ($null -ne $resp) {
            $Ready = $true
            break
        }
    } catch {
        # keep waiting
    }
}

$LanIp = ""
try {
    $VirtualPattern = 'VMware|Virtual|vEthernet|WSL|Radmin|Tailscale|ZeroTier|Loopback|Hyper-V|TAP|TUN|Bluetooth'
    $NetConfigs = Get-NetIPConfiguration -ErrorAction SilentlyContinue | Where-Object {
        $_.NetAdapter.Status -eq 'Up' -and
        $_.InterfaceAlias -notmatch $VirtualPattern -and
        $_.InterfaceDescription -notmatch $VirtualPattern -and
        $null -ne $_.IPv4Address
    }
    $Preferred = $NetConfigs | Where-Object { $null -ne $_.IPv4DefaultGateway } | Select-Object -First 1
    if (-not $Preferred) {
        $Preferred = $NetConfigs | Select-Object -First 1
    }
    if ($Preferred) {
        $LanIp = ($Preferred.IPv4Address | Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' } | Select-Object -First 1 -ExpandProperty IPAddress)
    }
    if (-not $LanIp) {
        $LanIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
            $_.IPAddress -notmatch '^(127\.|169\.254\.)' -and
            $_.PrefixOrigin -ne 'WellKnown' -and
            $_.InterfaceAlias -notmatch $VirtualPattern
        } | Select-Object -First 1 -ExpandProperty IPAddress)
    }
} catch {
    $LanIp = ""
}

Write-Host ""
if ($Ready) {
    Write-Host "Saltfish Docker 服务已就绪！" -ForegroundColor Green
} else {
    Write-Host "容器已启动，请稍等几秒后访问查看（或运行 docker compose logs -f 排查）。" -ForegroundColor Yellow
}
Write-Host ("  本机访问：http://127.0.0.1:{0}" -f $Port)
if ($LanIp) {
    Write-Host ("  手机局域网：http://{0}:{1}" -f $LanIp, $Port)
}
Write-Host "  常用命令：docker compose logs -f | docker compose down | docker compose restart"
