cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(BLE)

target_sources(app PRIVATE
    src/main.c
    src/ble_app.c
    src/ble_audio.c
    src/mic_pdm.c        # PDM microphones (boards with pdm0 enabled)
    src/audio_synth.c    # synthetic audio (boards without pdm0, e.g. Feather)
    src/sd_recorder.c    # WAV files on the SD card (boards with ffs1)
    src/stream_dsp.c
    src/dev_clock.c      # date and time set by the app (file names)
    src/file_service.c   # list / send SD card recordings to the app
    src/ota.c
    src/device_info.c
    src/bs_classify.c    # bowel-sound detection (signal features, no ML)
)

target_include_directories(app PRIVATE src)