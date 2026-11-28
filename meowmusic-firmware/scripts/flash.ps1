# Build / flash / monitor helper for the xiaozhi-music ESP32-S3 firmware.
#
#   powershell -File flash.ps1 -Mode ports
#   powershell -File flash.ps1 -Mode build -ServerUrl "http://192.168.2.221:2233"
#   powershell -File flash.ps1 -Mode app            # app-only, keeps NVS/WiFi/binding
#   powershell -File flash.ps1 -Mode full -Port COM23
#   powershell -File flash.ps1 -Mode monitor
#
# ASCII only on purpose: Windows PowerShell 5.1 reads .ps1 as ANSI when the file
# has no BOM, so non-ASCII literals would print as garbage.

param(
    [ValidateSet("ports", "build", "app", "full", "monitor")]
    [string]$Mode = "app",
    [string]$Port = "",
    [string]$ServerUrl = "",
    [string]$ProjectDir = "E:\dev\xiaozhi-music",
    [int]$Baud = 460800,
    [int]$MonitorSeconds = 15,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

# --- toolchain (edit here if ESP-IDF moves) -----------------------------------
$IdfPath  = "E:\Espressif\frameworks\esp-idf-v5.5.4"
$IdfTools = "E:\Espressif"
$PyEnv    = "E:\Espressif\python_env\idf5.5_py3.11_env\Scripts"

function Find-Port {
    $names = [System.IO.Ports.SerialPort]::GetPortNames()
    if (-not $names) { return $null }
    # Prefer the USB-serial bridge used by these boards (CH340 / CP210x).
    $dev = Get-PnpDevice -Class Ports -ErrorAction SilentlyContinue |
           Where-Object { $_.Status -eq "OK" -and $_.FriendlyName -match "CH34|CP210|USB-SERIAL|Silicon" }
    foreach ($d in $dev) {
        if ($d.FriendlyName -match "\((COM\d+)\)") { return $Matches[1] }
    }
    return $names[0]
}

function Resolve-Port {
    if ($Port) { return $Port }
    $p = Find-Port
    if (-not $p) { throw "No COM port found. Plug the board in, or pass -Port COM3." }
    Write-Host "[port] auto-detected $p"
    return $p
}

function Set-ServerUrl([string]$url) {
    $file = Join-Path $ProjectDir "main\server_config.h"
    if (-not (Test-Path $file)) { throw "not found: $file" }
    $text = [System.IO.File]::ReadAllText($file)
    $pattern = '#define MUSIC_SERVER_URL "[^"]*"'
    if ($text -notmatch $pattern) { throw "MUSIC_SERVER_URL define not found in $file" }
    $text = [regex]::Replace($text, $pattern, '#define MUSIC_SERVER_URL "' + $url + '"')
    # Write without BOM so the C preprocessor sees a clean first line.
    [System.IO.File]::WriteAllText($file, $text, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "[cfg] MUSIC_SERVER_URL -> $url"
}

function Invoke-Build {
    $env:PATH = "$PyEnv;" + $env:PATH
    $env:IDF_PATH = $IdfPath
    $env:IDF_TOOLS_PATH = $IdfTools
    if ($DryRun) {
        Write-Host "[dry] & `"$IdfPath\export.ps1`""
        Write-Host "[dry] python `"$IdfPath\tools\idf.py`" build"
        return
    }
    & (Join-Path $IdfPath "export.ps1") | Out-Null
    Push-Location $ProjectDir
    try {
        & python (Join-Path $IdfPath "tools\idf.py") build
        if ($LASTEXITCODE -ne 0) { throw "build failed (exit $LASTEXITCODE)" }
    } finally { Pop-Location }
    $bin = Join-Path $ProjectDir "build\xiaozhi.bin"
    if (Test-Path $bin) {
        $size = (Get-Item $bin).Length
        Write-Host ("[build] {0} = {1} bytes" -f $bin, $size)
    }
}

function Invoke-Flash([string]$target) {
    if ($DryRun) {
        Write-Host "[dry] flash target=$target port=$Port"
        return
    }
    Push-Location $ProjectDir
    try {
        if ($target -eq "app") {
            # 0x20000 = factory app partition; keeps NVS (WiFi creds, device token).
            & python -m esptool --chip esp32s3 -p $Port -b $Baud write_flash 0x20000 build\xiaozhi.bin
            if ($LASTEXITCODE -ne 0) { throw "flash failed (exit $LASTEXITCODE)" }
        }
        else {
            # Full image. Offsets come from flasher_args.json, never from memory.
            $meta = Get-Content (Join-Path $ProjectDir "build\flasher_args.json") -Raw | ConvertFrom-Json
            $cmd = @("-m", "esptool", "--chip", "esp32s3", "-p", $Port, "-b", $Baud, "write_flash")
            foreach ($prop in $meta.flash_files.PSObject.Properties) {
                $cmd += $prop.Name
                $cmd += (Join-Path $ProjectDir ("build\" + $prop.Value))
            }
            Write-Host ("[flash] " + ($cmd -join " "))
            & python @cmd
            if ($LASTEXITCODE -ne 0) { throw "flash failed (exit $LASTEXITCODE)" }
        }
    } finally { Pop-Location }
}

function Invoke-Monitor {
    Write-Host "[monitor] $Port for $MonitorSeconds s at 115200"
    $sp = New-Object System.IO.Ports.SerialPort $Port, 115200, "None", 8, "One"
    try {
        $sp.Open()
        $sb = New-Object System.Text.StringBuilder
        $sw = [Diagnostics.Stopwatch]::StartNew()
        while ($sw.Elapsed.TotalSeconds -lt $MonitorSeconds) {
            if ($sp.BytesToRead -gt 0) { [void]$sb.Append($sp.ReadExisting()) }
            Start-Sleep -Milliseconds 150
        }
        $sp.Close()
        $text = $sb.ToString()
        Write-Host ("[monitor] {0} bytes" -f $text.Length)
        $text -split "`n" | Select-Object -Last 30
    } catch {
        Write-Host ("[monitor] error: " + $_.Exception.Message)
    } finally {
        if ($sp.IsOpen) { $sp.Close() }
    }
}

# --- main --------------------------------------------------------------------
switch ($Mode) {
    "ports" {
        [System.IO.Ports.SerialPort]::GetPortNames()
        Get-PnpDevice -Class Ports -ErrorAction SilentlyContinue |
            Select-Object Status, FriendlyName | Format-Table -AutoSize
    }
    "monitor" {
        $Port = Resolve-Port
        Invoke-Monitor
    }
    default {
        if ($ServerUrl -and -not $DryRun) { Set-ServerUrl $ServerUrl }
        elseif ($ServerUrl) { Write-Host "[dry] MUSIC_SERVER_URL -> $ServerUrl" }
        Invoke-Build
        if ($Mode -eq "app" -or $Mode -eq "full") {
            $Port = Resolve-Port
            if (-not $DryRun -and -not (Test-Path (Join-Path $ProjectDir "build\xiaozhi.bin"))) {
                throw "build\xiaozhi.bin missing, build first"
            }
            Invoke-Flash $Mode
        }
    }
}
