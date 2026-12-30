# Compile only. Does not replace the server OTA image or flash a board.
param([switch]$Mpu,[switch]$Fast,[switch]$Air,[switch]$StaticFour,[switch]$StaticMpu,[switch]$StaticIcm)
$ErrorActionPreference='Stop'
$cli=(Get-Command arduino-cli -ErrorAction SilentlyContinue).Source
if (!$cli) {$cli='C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe'}
Push-Location (Split-Path $PSScriptRoot)
try {
  python -X utf8 tools/gen_devices.py
  if ($LASTEXITCODE) { throw 'Device registry' }
  $flags='compiler.cpp.extra_flags=-DBMI160_PROBE -DBMI_CAL'
  $out='build/bmi-cal2'
  if ($Air) { $Fast=$true; $flags+=" -DBMI_RADIO -DBMI_CAL_AIR" }
  if ($Fast -and $Mpu -and !$Air) { throw 'Fast norm capture requires BMI160' }
  if ($Fast) { $flags+=' -DBMI_CAL_FAST'; $out='build/bmi-cal3' }
  if ($Air) { $out="build/bmi-cal-air5" }
  if ($Mpu) { $flags+=' -DMPU_DUAL'; $out=if ($Air) {'build/mpu-cal-air5'} else {'build/mpu-cal1'} }
  if ($StaticMpu -or $StaticIcm) {
    if ($StaticFour -or $Mpu -or $Fast -or $Air -or ($StaticMpu -and $StaticIcm)) { throw 'Choose one static profile' }
    $flags+=' -DBMI_STATIC4'
    if ($StaticMpu) { $flags+=' -DSTATIC_MPU_PAIR'; $out='build/mpu-static2' }
    else { $flags+=' -DSTATIC_ICM_PAIR'; $out='build/icm-static2' }
  }
  if ($StaticFour) {
    if ($Mpu -or $Fast -or $Air) { throw 'StaticFour is a dedicated BMI160 profile' }
    $flags+=' -DBMI_STATIC4'
    $out='build/bmi-static4'
  }
  & $cli compile --build-path "$out-obj" --libraries firmware/libraries --jobs 5 -b 'esp32:esp32:XIAO_ESP32S3:LoopCore=0,EventsCore=0,PSRAM=opi' --build-property $flags --output-dir $out firmware/prime_lab
  if ($LASTEXITCODE) { throw 'Compilation failed' }
} finally { Pop-Location }
