#ifndef PHONE_STREAM_H
#define PHONE_STREAM_H

#include <stdbool.h>
#include <stdint.h>

/*
 * Audio streamed from the phone app to the DAC (haptic actuator).
 *
 * Packet (one Audio In write): [u16 seq][i16 predictor L][u8 index L][i16 predictor R][u8 index R]
 * followed by one byte per stereo frame: IMA ADPCM, left in the low nibble,
 * right in the high nibble. 8 kHz stereo; every packet carries its own decoder
 * state so it decodes independently.
 *
 * Flow control: the phone may send one packet per credit. The board grants
 * PHONE_STREAM_QUEUE_DEPTH credits at start, then one more per packet played.
 */

#define PHONE_STREAM_SAMPLE_RATE 8000U
#define PHONE_STREAM_HEADER_SIZE 8U
//#define PHONE_STREAM_MAX_FRAMES 236U /* 8 + 236 bytes = one 244-byte ATT write */
//#define PHONE_STREAM_QUEUE_DEPTH 16U  /* ~470 ms of audio */
/*
 * Fixed frames per packet. The I2S block is always this size, so every packet
 * must carry exactly this many frames (a shorter packet would play as a gap).
 * 8 + 174 = 182 bytes = one write at ATT MTU 185, the value iOS has long
 * negotiated; larger MTUs (Android, newer iOS) still fit.
 */
#define PHONE_STREAM_MAX_FRAMES 174U
#define PHONE_STREAM_QUEUE_DEPTH 16U  /* ~350 ms of audio (16 x 21.75 ms) */

typedef bool (*phone_stream_stop_cb_t)(void *context);
/* Hands credits back to the phone; also reports the underrun count. */
typedef void (*phone_stream_credit_cb_t)(uint16_t credits, uint16_t underruns);

/* Open the queue for a new stream (before telling the phone to start sending). */
void Phone_Stream_Prepare(void);
/* Called from Bluetooth for each Audio In write; never blocks. */
void Phone_Stream_Push(const uint8_t *data, uint16_t length);
/* The phone has sent everything: play what is queued, then finish. */
void Phone_Stream_End(void);
bool Phone_Stream_Is_Active(void);

/* Runs on the main thread until stopped, ended, or starved at start. */
int Phone_Stream_Run(phone_stream_stop_cb_t stop_cb,
                     void *stop_context,
                     phone_stream_credit_cb_t credit_cb);

#endif /* PHONE_STREAM_H */
