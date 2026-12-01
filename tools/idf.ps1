# 在 ESP-IDF 环境里跑 idf.py，并给出可靠的退出码（eim run 失败时也返回 0）。
# 用法：powershell -File tools/idf.ps1 <项目目录> <idf.py 参数...>
#   例：powershell -File tools/idf.ps1 firmware/kernel build
#       powershell -File tools/idf.ps1 firmware/rescue -p COM3 flash
# 日志写到 out/logs/<项目名>-<动作>.log，屏幕只打印最后 30 行。
# 不用 param()：PowerShell 会把 idf.py 的 -p 当成参数名缩写吞掉
if ($args.Count -lt 1) { Write-Output 'usage: idf.ps1 <project> <idf.py args...>'; exit 2 }
$Project = [string]$args[0]
$IdfArgs = @($args | Select-Object -Skip 1 | ForEach-Object { [string]$_ })
$ErrorActionPreference = 'Stop'
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
$root = Split-Path -Parent $PSScriptRoot
$projDir = (Resolve-Path (Join-Path $root $Project)).Path
$name = Split-Path -Leaf $projDir
$action = ($IdfArgs | Where-Object { $_ -notmatch '^-' -and $_ -notmatch '^COM\d+$' } | Select-Object -Last 1)
if (-not $action) { $action = 'run' }
$logDir = Join-Path $root 'out/logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "$name-$action.log"
$cmd = 'idf.py -C "' + $projDir + '" ' + ($IdfArgs -join ' ')
$ErrorActionPreference = 'Continue'
foreach ($v in 'MSYSTEM','MSYSTEM_PREFIX','MINGW_PREFIX') { Remove-Item "Env:$v" -ErrorAction SilentlyContinue }
# 日志存 UTF-8（PowerShell 5.1 的 *> 默认写 UTF-16，Bash 里 grep 不到）
& eim run $cmd *>&1 | ForEach-Object { "$_" } | Set-Content -Encoding UTF8 $log
$text = Get-Content $log -Raw
Get-Content $log -Tail 30
$ok = $true
if ($IdfArgs -contains 'build' -or $IdfArgs -contains 'flash' -or $IdfArgs -contains 'app') {
    if ($text -notmatch 'Project build complete|Done|Hard resetting') { $ok = $false }
}
if ($text -match 'FAILED:|ninja: build stopped|CMake Error|A fatal error occurred|error: ') { $ok = $false }
if ($IdfArgs -contains 'flash' -and $text -notmatch 'Hard resetting|Leaving') { $ok = $false }
Write-Output "LOG: $log"
if ($ok) { Write-Output 'RESULT: OK'; exit 0 } else { Write-Output 'RESULT: FAILED'; exit 1 }
