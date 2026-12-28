# Compile only. Separate image for motor #10 and coil controllers, never staged for OTA.
param([switch]$CoilBmi,[switch]$RimTach)
if ($CoilBmi -and $RimTach) { throw "Choose one profile" }
$ErrorActionPreference = 'Stop'
$cli = (Get-Command arduino-cli -ErrorAction SilentlyContinue).Source
if (!$cli) { $cli = 'C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe' }
Push-Location (Split-Path $PSScriptRoot)
try {
  python -X utf8 tools/gen_devices.py
  if ($LASTEXITCODE) { throw 'Device registry' }
  $profile = if ($CoilBmi) { '-DCOIL_BMI' } else { '-DBMI_MOTOR_BRIDGE' }
  $output = if ($CoilBmi) { 'build/coil-bmi1' } else { 'build/bmi-bridge4' }
  if ($RimTach) {
    $profile = '-DRIM_TACH'
    $output = 'build/rim-tach1'
  }
  & $cli compile --build-path "$output-obj" --libraries firmware/libraries --jobs 5 -b 'esp32:esp32:XIAO_ESP32S3:LoopCore=0,EventsCore=0,PSRAM=opi' --build-property "compiler.cpp.extra_flags=$profile" --output-dir $output firmware/prime_lab
  if ($LASTEXITCODE) { throw 'Compilation failed' }
} finally { Pop-Location }
