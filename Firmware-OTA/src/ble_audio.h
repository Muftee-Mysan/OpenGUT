#ifndef BLE_AUDIO_H
#define BLE_AUDIO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <zephyr/kernel.h>
#include <zephyr/bluetooth/uuid.h>

#include "bs_classify.h"

/*
 * OpenGUT GATT service, protocol version 2. UUIDs and formats must match
 * ble_audio_manager.dart in the app.
 *
 *   ...abd  Audio     notify  live audio (packet format below)
 *   ...abe  Format    read    u32 LE stream rate, u8 channels, u8 bits,
 *                             u8 packet version (3), u8 codec (0 = PCM),
 *                             u8 protocol version (2)
 *   ...abf  Status    read,   u8 flags (STATUS_*), u8 result of the last
 *                     notify  command (0 = OK, else the errno number),
 *                             u32 LE live frames sent, u32 LE live frames
 *                             dropped on the device, u32 LE seconds since
 *                             the recording started (0 = not recording).
 *                             Notified on every change, and once a second
 *                             while the mics are on.
 *   ...ac1  Control   write   [opcode][arguments], see OP_* below
 *   ...ac2  Response  notify  [opcode][result][payload]: result 0 = done,
 *                             RESULT_MORE = one of several entries / data,
 *                             else the errno number.
 *   ...ac3  Events    read,   bowel-sound events from the board's feature-
 *                     notify  based classifier (bs_classify.c), one message
 *                             per event, layout below. Reading gives the
 *                             last message (session totals) after connecting.
 *
 * Live audio packets:
 *   bytes 0..1 : u16 LE index of the first frame in this packet
 *   bytes 2..n : interleaved int16 LE samples  L0 R0 L1 R1 ...
 */

#define BT_UUID_AUDIO_SERVICE_VAL \
    BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x1234, 0x1234, 0x123456789abc)
#define BT_UUID_AUDIO_CHAR_VAL \
    BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x1234, 0x1234, 0x123456789abd)
#define BT_UUID_AUDIO_FORMAT_VAL \
    BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x1234, 0x1234, 0x123456789abe)
#define BT_UUID_AUDIO_STATUS_VAL \
    BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x1234, 0x1234, 0x123456789abf)
#define BT_UUID_AUDIO_CONTROL_VAL \
    BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x1234, 0x1234, 0x123456789ac1)
#define BT_UUID_AUDIO_RESPONSE_VAL \
    BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x1234, 0x1234, 0x123456789ac2)
#define BT_UUID_AUDIO_EVENTS_VAL \
    BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x1234, 0x1234, 0x123456789ac3)

/* Events message layout: BS_MSG_* in bs_classify.h. */

#define PROTOCOL_VERSION     2

/* Status flags (Status byte 0). Recording and live audio are independent. */
#define STATUS_RECORDING     BIT(0)   /* writing a WAV file to the SD card */
#define STATUS_STREAMING     BIT(1)   /* sending live audio to the app */
#define STATUS_TRANSFER      BIT(2)   /* sending a file to the app */
#define STATUS_CLOCK_SET     BIT(3)   /* the app has set the date and time */
#define STATUS_ANALYSING     BIT(4)   /* live analysis on (see OP_LIVE_ANALYSIS) */

/*
 * Control opcodes. Every command gets a Response with the same opcode.
 *   REC_START     -> [result][file name]            e.g. "REC/20261212_014233.WAV"
 *   REC_STOP      -> [result][u32 bytes][file name]
 *   STREAM_START  -> [result]
 *   STREAM_STOP   -> [result]
 *   LIVE_ANALYSIS [u8 1 = on, 0 = off] -> [result]: the bowel-sound
 *                    classifier on the running recording; events on the
 *                    Events characteristic, times from the recording start.
 *                    Only while recording (EPERM otherwise); ends with the
 *                    recording. EBUSY while a file is being analysed.
 *   SET_TIME      [i64 LE unix seconds][i16 LE UTC offset, minutes] -> [result]
 *   LIST_FILES    -> per WAV file: [RESULT_MORE][u32 LE size][path]
 *                    then         [result][u16 LE count]
 *   READ_FILE     [path] -> data: [RESULT_MORE][u32 LE offset][bytes]
 *                           then  [result][u32 LE total bytes]
 *   CANCEL_READ   -> the running READ_FILE / ANALYZE_FILE ends with ECANCELED
 *   ANALYZE_FILE  [path] -> the board's bowel-sound classifier runs on the
 *                    WAV file (16 kHz, 16-bit); refused with EBUSY while the
 *                    mics are on (recording / live audio):
 *                    progress: [RESULT_MORE][0][u32 LE done ms][u32 LE total ms]
 *                    events:   [RESULT_MORE][1][event message, BS_MSG_LEN bytes]
 *                    then      [result][u32 LE ms analysed][u32 LE events]
 *                              [u16 LE x 6 kept events per type, SB..UNC]
 */
#define OP_REC_START         0x01
#define OP_REC_STOP          0x02
#define OP_STREAM_START      0x03
#define OP_STREAM_STOP       0x04
#define OP_LIVE_ANALYSIS     0x05
#define OP_SET_TIME          0x10
#define OP_LIST_FILES        0x20
#define OP_READ_FILE         0x21
#define OP_CANCEL_READ       0x22
#define OP_ANALYZE_FILE      0x23

#define RESULT_MORE          0xFF

/* Live audio is sent at a quarter of the microphone rate so it fits the
 * BLE link with room to spare: 4 kHz stereo = 16 KB/s, ~67 packets/s.
 * That carries everything up to ~1.8 kHz, where almost all bowel-sound
 * energy is. The SD card gets the full 16 kHz. */
#define STREAM_RATE_HZ       4000
#define STREAM_CHANNELS      2
#define STREAM_BLOCK_FRAMES  240                     /* 60 ms */

struct stream_block {
    uint16_t first_frame;                            /* frame index, wraps */
    int16_t s[STREAM_BLOCK_FRAMES * STREAM_CHANNELS];
};

/* A command written to the Control characteristic. */
#define CMD_MAX_LEN          72
struct ble_cmd {
    uint8_t len;
    uint8_t data[CMD_MAX_LEN];   /* data[0] = opcode */
};

/* ---- Live audio ---- */

/* True while a phone is connected, has turned on audio notifications, and
 * no firmware upload is running. */
bool ble_audio_listening(void);

/* Queue one block for sending. Returns 0, -ENOTCONN or -ENOMEM (full). */
int ble_audio_send(const struct stream_block *blk);

/* Zero the sent / dropped frame counters (when live audio starts). */
void ble_audio_reset_counters(void);

/* ---- Commands and responses ---- */

/* Next recording / live audio / clock command (main loop). File commands
 * go to ble_audio_get_file_command() instead. Returns 0 or -EAGAIN. */
int ble_audio_get_command(struct ble_cmd *cmd, k_timeout_t timeout);

/* Next LIST_FILES / READ_FILE command (file service thread). */
int ble_audio_get_file_command(struct ble_cmd *cmd, k_timeout_t timeout);

/* True once CANCEL_READ arrived; reading it clears it. */
bool ble_audio_take_cancel(void);

/* Send [opcode][result][payload] on the Response characteristic.
 * result: 0, RESULT_MORE, or a negative errno (sent as its number).
 * Waits while the Bluetooth buffers are full. Returns 0 or -errno
 * (-ENOTCONN when nobody listens). */
int ble_audio_respond(uint8_t op, int result, const void *payload, size_t len);

/* Largest payload ble_audio_respond() can carry on this connection. */
size_t ble_audio_response_max(void);

/* ---- Status ---- */

/* Publish the device state (flags without STATUS_TRANSFER /
 * STATUS_CLOCK_SET, which are tracked here) and the last result. */
void ble_audio_set_status(uint8_t flags, int result);

/* Recording start time (k_uptime_get()), or 0 when not recording. */
void ble_audio_set_recording_since(int64_t uptime_ms);

/* File transfer running (sets STATUS_TRANSFER). */
void ble_audio_set_transfer(bool active);

/* ---- Bowel-sound events ---- */

/* Keep msg (BS_MSG_LEN bytes) for reading and notify it if the app
 * listens. Never blocks; an event the link has no room for is dropped
 * (the totals in the next message are still right). */
void ble_audio_send_event(const uint8_t *msg);

#endif /* BLE_AUDIO_H */
