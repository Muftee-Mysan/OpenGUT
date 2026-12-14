# SPDX-License-Identifier: Apache-2.0

cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(OpenGutv1)

set(BHI360_DIR ${CMAKE_CURRENT_LIST_DIR}/lib/bhi360)
file(GLOB BHI360_SOURCES ${BHI360_DIR}/*.c)

target_sources(app PRIVATE
	src/main.c
	src/app_config.c
	src/ble.c
	src/remote.c
	src/phone_stream.c
	src/led.c
	src/PDM.c
	src/Playback.c
	src/SD.c
	src/switches.c
	src/imu.c
	src/imu_log.c
	src/imu_store.c
	src/ble_imu.c
	src/ota.c
	src/device_info.c
	src/ble_file.c
	src/bs_classify.c
	src/i2s_tx_mem.c
	${BHI360_SOURCES}
)

# Bosch BHI360 SensorAPI + firmware image (lib/bhi360/README.md). Boards without an IMU
# (v1) build stubs; the unused 88 KB image is then dropped by the linker.
target_include_directories(app PRIVATE ${BHI360_DIR} ${BHI360_DIR}/firmware)

set(pyocd_target_args "--allow-initial-erase")

# The classifier runs ~40 % of a CPU on noisy audio at -Os: build it for speed.
set_source_files_properties(src/bs_classify.c PROPERTIES COMPILE_OPTIONS "-O2")
