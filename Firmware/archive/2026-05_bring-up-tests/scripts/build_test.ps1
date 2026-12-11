param(
    [Parameter(Mandatory = $true)]
    [ValidateSet(
        "01_vdd_3v3",
        "02_buttons_leds",
        "03_sd_write",
        "04_pdm_record_to_sd",
        "05_i2s_sine_output",
        "06_i2s_wav_playback",
        "07_realtime_feedback",
        "08_full_integration",
        "09_sd_readback",
        "10_i2s_start_stop"
    )]
    [string]$Test,

    [Parameter(Mandatory = $true)]
    [ValidateSet("V1", "V1.5", "V2")]
    [string]$Hardware,

    [string]$Board = "nrf52840dk/nrf52840",
    [string]$BuildRoot = "C:/tmp/opengut-tests"
)

$repoRoot = (Resolve-Path "$PSScriptRoot/../../..").Path
$testDir = Join-Path $repoRoot "Firmware/Test_Cases/$Test"
$overlay = Join-Path $repoRoot "Firmware/Test_Cases/common/$Hardware.overlay"
$buildDir = Join-Path $BuildRoot "$Test-$Hardware"

west build `
    -b $Board `
    --build-dir $buildDir `
    $testDir `
    --pristine `
    -- "-DDTC_OVERLAY_FILE=$overlay"
