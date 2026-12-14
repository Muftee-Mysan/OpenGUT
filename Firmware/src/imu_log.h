#ifndef IMU_LOG_H
#define IMU_LOG_H

#include <stdbool.h>
#include <stdint.h>

/*
 * <recording>_imu.csv next to each WAV. One writer: the audio capture thread opens,
 * writes and closes the file, so the card sees one stream of writes. The IMU thread
 * only appends text to a RAM buffer.
 *
 * File format (documented in Firmware/README.md):
 *   # comment lines (settings, calibration, axis matrix)
 *   ticks,sensor,x,y,z
 *   <ticks>,a|g|gr|la,<x>,<y>,<z>   raw counts, ticks = BHI360 time in 1/64000 s
 *   <ticks>,am|nm,0,0,0             any-motion / no-motion event
 *   <ticks>,acc,<sensor id>,<0-3>,0 calibration accuracy
 *   <ticks>,sync,<uptime>,0,0       BHI360 time <ticks> = nRF uptime <uptime> (1/32768 s)
 *   ,audio,<frames>,<uptime>,       audio frame <frames> arrived at nRF uptime <uptime>
 */

/* Main thread at boot: log IMU data with recordings (config.json "imu" and an IMU present). */
void Imu_Log_Set_Wanted(bool wanted);

/* Audio thread. */
int Imu_Log_Open(const char *wav_path, uint32_t audio_rate, uint16_t channels);
void Imu_Log_Audio_Sync(uint32_t frames_end, int64_t uptime_ticks);
int Imu_Log_Service(void);  /* writes buffered text to the card */
int Imu_Log_Close(void);
bool Imu_Log_Is_Open(void);

/* IMU thread. */
void Imu_Log_Comment(const char *text);
void Imu_Log_Record(uint8_t kind, uint32_t ticks, int16_t x, int16_t y, int16_t z);
void Imu_Log_Imu_Sync(uint64_t bhi_ticks, int64_t uptime_ticks);

void Imu_Log_Stats(uint32_t *records, uint32_t *dropped);

#endif /* IMU_LOG_H */
