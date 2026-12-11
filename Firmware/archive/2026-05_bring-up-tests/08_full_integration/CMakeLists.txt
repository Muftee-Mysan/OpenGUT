cmake_minimum_required(VERSION 3.20.0)
if(NOT DEFINED DTC_OVERLAY_FILE)
    set(DTC_OVERLAY_FILE ${CMAKE_CURRENT_LIST_DIR}/../common/V1.overlay)
endif()
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(OpenGUT_Test_08_Full_Integration)

target_include_directories(app PRIVATE ${CMAKE_CURRENT_LIST_DIR}/../common/include)
target_sources(app PRIVATE
    src/main.c
    ../common/src/test_led.c
    ../common/src/test_switches.c
    ../common/src/test_power.c
    ../common/src/test_sd.c
    ../common/src/test_audio.c
)
