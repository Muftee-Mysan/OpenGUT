#ifndef REMOTE_H
#define REMOTE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/*
 * Bridge between the phone app (Bluetooth thread) and the main loop.
 * Commands are queued for main; the device state lives here so Bluetooth can
 * report it without touching main's variables.
 */

typedef enum {
    REMOTE_SELECT_MODE = 0,
    REMOTE_START_MODE,
    REMOTE_STOP_MODE,
    REMOTE_START_PHONE_STREAM, /* Playback, with audio streamed from the phone */
} remote_action_t;

typedef struct {
    remote_action_t action;
    uint8_t mode;
} remote_cmd_t;

/* Commands from the app (safe to call from Bluetooth callbacks). */
int Remote_Post(remote_action_t action, uint8_t mode);
bool Remote_Get(remote_cmd_t *cmd);
void Remote_Flush(void);
/* True once after the app asked to stop the running mode. */
bool Remote_Take_Stop(void);

/* Device state, written by main and read by Bluetooth. */
void Remote_Set_Mode(uint8_t mode, bool running);
void Remote_Set_Last_Result(int result);
uint8_t Remote_Mode(void);
bool Remote_Is_Running(void);
uint32_t Remote_Elapsed_Ms(void);
int8_t Remote_Last_Result(void);

struct tm;

/* Wall clock from the phone (the board has no RTC); lost at power-off. */
void Remote_Set_Clock(int64_t unix_seconds, int16_t utc_offset_minutes);
/* Fills local_time and returns true once the phone has set the clock. */
bool Remote_Get_Local_Time(struct tm *local_time);

/* SD file played in Playback mode; set from config.json, then by the app until power-off. */
void Remote_Set_Playback_File(const char *name);
void Remote_Get_Playback_File(char *buffer, size_t buffer_size);

#endif /* REMOTE_H */
