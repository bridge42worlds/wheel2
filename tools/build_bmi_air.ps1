# Compile only. Does not replace the server OTA image or flash a board.
param([switch]$Dual,[switch]$Mpu)
$ErrorActionPreference='Stop'
$cli=(Get-Command arduino-cli -ErrorAction SilentlyContinue).Source
if (!$cli) {$cli='C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe'}
Push-Location (Split-Path $PSScriptRoot)
try {
  python -X utf8 tools/gen_devices.py
  if ($LASTEXITCODE) { throw 'Device registry' }
  $flags='compiler.cpp.extra_flags=-DBMI160_PROBE -DBMI25_TEST -DBMI25_FOUR -DBMI_WINDOWS -DBMI_RADIO'
  $out='build/bmi-air4'
  if ($Dual -or $Mpu) { $flags+=' -DBMI_DUAL'; $out='build/bmi-dual2' }
  if ($Mpu) { $flags+=' -DMPU_DUAL'; $out='build/mpu-dual2' }
  & $cli compile --libraries firmware/libraries --jobs 5 -b 'esp32:esp32:XIAO_ESP32S3:LoopCore=0,EventsCore=0,PSRAM=opi' --build-property $flags --output-dir $out firmware/prime_lab
  if ($LASTEXITCODE) { throw 'Compilation failed' }
} finally { Pop-Location }
