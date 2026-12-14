# SPDX-License-Identifier: Apache-2.0
#
# Stand-alone BHI360 IMU test for the v3 PCB: streams accelerometer and
# gyroscope samples over BLE to Software/imu_viewer. Once it works, the IMU
# code moves into the main firmware (one firmware) and this test goes away.

cmake_minimum_required(VERSION 3.20.0)

# Same board pins as the main firmware, plus the IMU additions.
set(DTC_OVERLAY_FILE
    "${CMAKE_CURRENT_LIST_DIR}/../../nrf52840dk_nrf52840.overlay;${CMAKE_CURRENT_LIST_DIR}/imu.overlay")

find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(OpenGUT_IMU_Test)

set(BHI360_DIR ${CMAKE_CURRENT_LIST_DIR}/../../lib/bhi360)
file(GLOB BHI360_SOURCES ${BHI360_DIR}/*.c)

target_sources(app PRIVATE
	src/main.c
	src/board.c
	src/imu.c
	src/imu_ble.c
	src/imu_store.c
	${BHI360_SOURCES}
)

target_include_directories(app PRIVATE ${BHI360_DIR} ${BHI360_DIR}/firmware)
