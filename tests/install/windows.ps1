<#
Installs the server on Docker Desktop for Windows with the steps of the README, and looks whether it works. Nobody signs in to
Steam here: the test ends at Steam's sign-in page, so the game is never downloaded.

Run it in PowerShell on the desktop of the PC, not over SSH: Docker can only fetch images there.

    powershell -ExecutionPolicy Bypass -File tests\install\windows.ps1 -Files C:\path\to\repo
    ... -Image ghcr.io/matthewariel/dsp-nebula-server:dev     the image to test (default: latest)
    ... -From ghcr.io/matthewariel/dsp-nebula-server:1.2.0    installed first, then updated to -Image
    ... -Local            both images are on this PC already and are not fetched
    ... -Folder C:\x      where the test keeps its two files (default C:\test\dsp-nebula)
    ... -WindowsFolder    docker-compose.yml with a folder of Windows, instead of the README's file with a volume
    ... -Keep             leaves everything as it is at the end, for a look at it or a try from another machine
    ... -Clean            only removes what an earlier run has left

It needs Docker Desktop with Linux containers and about 4 GB for the images. Containers, volume and project are called
dsp-nebula-install-test, and only those are removed at the end. Ports 8469 and 8479 must be free.
Exit 0 pass, 1 a check failed, 2 the test itself could not work.
#>
param(
    [string]$Files = (Split-Path (Split-Path $PSScriptRoot)),
    [string]$Image = 'ghcr.io/matthewariel/dsp-nebula-server:latest',
    [string]$From = 'ghcr.io/matthewariel/dsp-nebula-server:1.2.0',
    [string]$Folder = 'C:\test\dsp-nebula',
    [switch]$Local,
    [switch]$WindowsFolder,
    [switch]$Keep,
    [switch]$Clean
)
$ErrorActionPreference = 'Stop'
$Own = 'dsp-nebula-install-test'
$Page = 'http://localhost:8479'
$Source = if ($WindowsFolder) { 'docker-compose.yml' } else { 'docker-compose.windows.yml' }
$script:Failures = 0

function Say($text) { Write-Host ('{0:HH:mm:ss}  {1}' -f (Get-Date), $text) }

# One line for each thing that is looked at. A failed one is counted, and the run goes on to show the others too.
function Check($what, $good, $seen = '') {
    if ($good) { Say "pass  $what" } else { $script:Failures++; Say "FAIL  $what. Seen: $seen" }
}

# Windows PowerShell takes every line that docker writes about its progress for an error, so they are only collected here.
# What counts is the exit code.
function Invoke-Docker([string[]]$Words, [switch]$MayFail) {
    $before = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $lines = @(& docker @Words 2>&1 | ForEach-Object { "$_" })
    $code = $LASTEXITCODE
    $ErrorActionPreference = $before
    if ($code -ne 0 -and -not $MayFail) { throw "docker $($Words -join ' ') ended with ${code}: $(($lines | Select-Object -Last 8) -join ' / ')" }
    return ($lines -join "`n")
}

function Invoke-Compose([string[]]$Words, [switch]$MayFail) {
    Invoke-Docker (@('compose', '-p', $Own, '-f', (Join-Path $Folder $Source), '-f', (Join-Path $Folder 'test.yml')) + $Words) -MayFail:$MayFail
}

# What the page says about the server, or nothing while it does not answer.
function Get-State {
    try { return (Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 "$Page/api/state").Content | ConvertFrom-Json } catch { return $null }
}

# The first start fetches Steam, which can take minutes on a slow line.
function Wait-SignIn($when) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $state = $null
    while ($watch.Elapsed.TotalSeconds -lt 900) {
        $state = Get-State
        if ($state -and $state.status.state -eq 'waiting-for-sign-in') { break }
        if ($state -and $state.status.state -in 'failed', 'steam-stopped') { break }
        Start-Sleep -Seconds 1
    }
    $seen = if ($state) { $state.status.state } else { 'the page does not answer' }
    Check "$when the page shows the Steam sign-in, after $([int]$watch.Elapsed.TotalSeconds) s" ($seen -eq 'waiting-for-sign-in' -and $state.vnc) $seen
    if ($seen -ne 'waiting-for-sign-in') { Write-Host (Invoke-Docker 'logs', '--tail', '25', $Own -MayFail); throw 'without the sign-in page the rest says nothing' }
}

# A file beside the project's own one gives container, volume and image other names. Everything else stays as people get it.
function Set-Image($name) {
    $text = "services:`n  dsp-nebula:`n    image: $name`n    container_name: $Own`n"
    if (-not $WindowsFolder) { $text += "volumes:`n  data:`n    name: $Own`n" }
    # Without the mark at the start of a file that Windows PowerShell would write for UTF-8.
    [IO.File]::WriteAllText((Join-Path $Folder 'test.yml'), $text)
}

function Remove-Own {
    if (Test-Path (Join-Path $Folder 'test.yml')) { Invoke-Compose 'down', '-v', '-t', '30' -MayFail | Out-Null }
    Invoke-Docker 'rm', '-f', $Own -MayFail | Out-Null
    Invoke-Docker 'volume', 'rm', $Own -MayFail | Out-Null
    foreach ($name in 'docker-compose.yml', 'docker-compose.windows.yml', 'test.yml', 'dsp-nebula') {
        $path = Join-Path $Folder $name
        if (Test-Path $path) { Remove-Item -Recurse -Force $path }
    }
}

# A save, a backup and a setting, and what they look like now. Made up: the test only has to find them again.
$Kept = '/appdata/data/docs/Dyson Sphere Program/Save/install-test.txt', '/appdata/backups/install-test.txt'
function Get-Sums { Invoke-Docker (@('exec', $Own, 'sha256sum') + $Kept) -MayFail }

function Get-KeptSetting { try { (Invoke-RestMethod -TimeoutSec 20 "$Page/api/settings").values.backup_keep } catch { "$_" } }

function Test-Kept($when) {
    $now = Get-Sums
    Check "$when saves and backups are unchanged" ($now -eq $script:Sums) $now
    $number = Get-KeptSetting
    Check "$when the settings are kept" ($number -eq 30) $number
}

try {
    $kind = Invoke-Docker 'version', '--format', '{{.Server.Os}} {{.Server.Version}}'
    if (-not $kind.StartsWith('linux')) { throw 'Docker Desktop runs Windows containers. Right-click its icon and choose "Switch to Linux containers".' }
    New-Item -ItemType Directory -Force $Folder | Out-Null
    Remove-Own
    if ($Clean) { Say 'Removed what an earlier run has left'; exit 0 }
    foreach ($port in 8469, 8479) {
        if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) { throw "port $port is in use. Stop the program that has it, then run this again." }
    }
    Say "Docker $kind, $([Environment]::OSVersion.VersionString), $Source"

    Copy-Item (Join-Path $Files $Source) $Folder
    Set-Image $From
    if (-not $Local) { Say "Fetching $From"; Invoke-Compose 'pull' | Out-Null }
    Invoke-Compose 'up', '-d' | Out-Null
    Wait-SignIn 'after the install'

    # Memory: what Docker may use, all of it together. The README plans 12 GB for a new game.
    $inside = Invoke-Docker 'exec', $Own, 'sed', '-n', 's/^MemTotal: *\([0-9]*\) kB/\1/p', '/proc/meminfo'
    $limit = Invoke-Docker 'inspect', '-f', '{{.HostConfig.Memory}}', $Own
    Check 'the container has no memory limit of its own' ($limit -eq '0') $limit
    Say ('note  the container may use {0:N1} GB{1}' -f ([double]$inside / 1MB), $(if ([double]$inside / 1MB -lt 11.5) { ', less than the 12 GB for a new game: see Memory in the README' }))
    $time = Invoke-Docker 'inspect', '-f', '{{.HostConfig.Init}} {{.Config.StopTimeout}}', $Own
    Check 'a stop has 150 seconds for the save' ($time -eq 'true 150') $time

    $mounts = Invoke-Docker 'inspect', '-f', '{{range .Mounts}}{{.Type}} {{.Name}} {{.Destination}};{{end}}', $Own
    $wanted = if ($WindowsFolder) { 'bind  /appdata;' } else { "volume $Own /appdata;" }
    Check 'everything is in the one place that the file names' ($mounts -eq $wanted) $mounts
    if ($WindowsFolder) { Check 'the folder of Windows has the files' (Test-Path (Join-Path $Folder 'dsp-nebula\steam\prefix')) 'no steam\prefix in it' }
    $others = Invoke-Docker 'exec', $Own, 'sh', '-c', 'find /appdata/ ! -type l ! -user 1000 | head -5'
    Check 'the files belong to the user of the server' ($others -eq '') $others

    # The ports: the game for everybody, the page only for this PC.
    $address = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | Select-Object -First 1).IPv4Address.IPAddress
    $game = @(Get-NetTCPConnection -State Listen -LocalPort 8469 -ErrorAction SilentlyContinue | ForEach-Object { $_.LocalAddress })
    Check 'the game port is open for other machines' ($game -contains '0.0.0.0' -or $game -contains '::') ($game -join ' ')
    $web = @(Get-NetTCPConnection -State Listen -LocalPort 8479 -ErrorAction SilentlyContinue | ForEach-Object { $_.LocalAddress })
    Check 'the page is open only for this PC' ($web.Count -gt 0 -and -not ($web | Where-Object { $_ -notin '127.0.0.1', '::1' })) ($web -join ' ')
    # Windows makes blocking rules while its question waits for an answer, and a blocking rule beats every other one.
    $blocked = @(Get-NetFirewallRule -Direction Inbound -Action Block -Enabled True -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*Docker*' })
    Check 'the firewall of Windows does not block Docker' ($blocked.Count -eq 0) ((($blocked | ForEach-Object { "$($_.DisplayName) ($($_.Profile))" }) -join ', ') + '. Press Allow when Windows asks, or remove these rules and allow com.docker.backend.exe')

    # No double quotes in what goes to docker: Windows PowerShell loses them on the way.
    Invoke-Docker (@('exec', '-u', '1000:1000', $Own, 'sh', '-c', 'IFS=; for f; do mkdir -p ${f%/*} && head -c 3000000 /dev/urandom | base64 > $f || exit 1; done', 'sh') + $Kept) | Out-Null
    $script:Sums = Get-Sums
    $headers = @{ 'X-DSP-Request' = '1'; 'Origin' = $Page }
    Invoke-RestMethod -Method Post -TimeoutSec 20 -Headers $headers -ContentType 'application/json' -Body '{"set":{"backup_keep":30}}' "$Page/api/settings" | Out-Null

    $watch = [Diagnostics.Stopwatch]::StartNew()
    Invoke-Compose 'stop' | Out-Null
    $code = Invoke-Docker 'inspect', '-f', '{{.State.ExitCode}}', $Own
    Check "stop ends by itself, after $([int]$watch.Elapsed.TotalSeconds) s" ($code -eq '0') "exit code $code"
    Invoke-Compose 'start' | Out-Null
    Wait-SignIn 'after stop and start'
    Test-Kept 'after stop and start'

    Say "Update to $Image"
    $old = Invoke-Docker 'inspect', '-f', '{{.Image}}', $Own
    Set-Image $Image
    if (-not $Local) { Invoke-Compose 'pull' | Out-Null }
    Invoke-Compose 'up', '-d' | Out-Null
    $new = Invoke-Docker 'inspect', '-f', '{{.Image}}', $Own
    Check 'the container has the new image' ($new -ne $old) $new
    Wait-SignIn 'after the update'
    Test-Kept 'after the update'

    Invoke-Compose 'down' | Out-Null
    Invoke-Compose 'up', '-d' | Out-Null
    Wait-SignIn 'after down and up'
    Test-Kept 'after down and up'
    $log = Invoke-Docker 'logs', $Own
    Check 'the log has no error' ($log -notmatch '(?m)\bERROR\b') (($log -split "`n" | Select-String 'ERROR' | Select-Object -First 3) -join ' / ')

    Say "From another machine on the same network, this has to connect: nc -vz $address 8469 (Linux), Test-NetConnection $address -Port 8469 (Windows)"
    if ($Keep) { Say 'The server is still running. Remove it with -Clean.' } else { Remove-Own; Say 'Removed the container, the volume and the files of this test' }
} catch {
    Say "BROKEN  $($_.Exception.Message)"
    if (-not $Keep) { Remove-Own }
    if ($script:Failures -eq 0) { exit 2 }
}
Say $(if ($script:Failures) { "$($script:Failures) failed" } else { 'All checks passed' })
exit ([int]($script:Failures -gt 0))
