# Bench only. Compile, never upload. Requires Arduino ESP32 and secrets configured locally.
param([switch]$ParallelBus,[switch]$Tune18,[switch]$Temperature,[switch]$FastClock)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$cli = (Get-Command arduino-cli -ErrorAction SilentlyContinue).Source
if (!$cli) { $cli = 'C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe' }
$flags = '-DWHEEL_BATCH_HZ=1000 -DWHEEL_TURNS=1 -DMPU_BOOT_TEST -DMPU_RAW_PROBE -DMPU_SIM16 -DMPU_GUARD -DMPU_BURST -DMPU_SIM24 -DMPU_TIGHT24 -DMPU_OVERLAP24'
$version='mpu24-net12'
if ($ParallelBus) { $version='mpu24-net14'; $flags+=' -DMPU_PARALLEL24' }
if ($Tune18) { $version='mpu24-net19'; $flags+=' -DMPU_PARALLEL24 -DMPU_TUNE18' }
if ($Temperature) {
    if (!$Tune18) { throw 'Temperature requires -Tune18' }
    $version='mpu24-net20'
    $flags+=' -DMPU_TEMP24'
}
if ($FastClock) {
    if (!$Temperature) { throw 'FastClock requires -Tune18 -Temperature' }
    $version='mpu24-net21'
    $flags+=' -DMPU_FAST_CLOCK'
}
Push-Location $root
try {
    & $cli compile --libraries firmware/libraries --jobs 5 -b 'esp32:esp32:XIAO_ESP32S3:LoopCore=0,EventsCore=0,PSRAM=opi' --build-property "compiler.cpp.extra_flags=$flags" --output-dir "build/$version" firmware/prime_lab
    if ($LASTEXITCODE) { throw "Arduino compilation failed ($LASTEXITCODE)" }
} finally {
    Pop-Location
}
