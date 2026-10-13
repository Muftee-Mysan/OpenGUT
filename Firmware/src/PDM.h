#ifndef PDM_H
#define PDM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/*
 * Audio engine. One capture thread owns the PDM mics and runs whenever at
 * least one consumer is active. Each 100 ms stereo block is handed to:
 *   - the SD recorder  (full rate, the complete record)
 *   - the I2S loopback (full rate, headphone jack)
 *   - the live stream  (decimated to PDM_STREAM_SAMPLE_RATE, best effort)
 * Consumers start and stop independently, e.g. stream while recording.
 */

#define PDM_STREAM_SAMPLE_RATE 4000U
#define PDM_STREAM_CHANNELS 2U

typedef enum {
    PDM_MICS_STEREO = 0, /* both mics: ambient = left channel, body = right channel */
    PDM_MICS_AMBIENT_ONLY, /* MK1, facing away from the body */
    PDM_MICS_BODY_ONLY,    /* MK2, on the abdomen (gut sounds) */
} pdm_mics_t;

/*
 * Receives one stream packet: first_frame is the index of its first 4 kHz
 * frame since the stream started (gaps reveal dropped packets), frames holds
 * frame_count interleaved little-endian int16 L/R frames. Called from the
 * capture thread, so it must not block.
 */
typedef void (*pdm_stream_sink_t)(uint32_t first_frame,
                                  const int16_t *frames,
                                  uint16_t frame_count);

int PDM_Validate_Sample_Rate(uint32_t sample_rate);
struct tm;

/* Recordings live in this folder on the card. */
#define PDM_RECORD_DIR "/SD:/REC"

/*
 * Next recording path: PDM_RECORD_DIR/<base><nnnn>[_YYYY-MM-DD_HH-MM-SS].wav, numbered one
 * past the highest existing <base><n>, so files sort in recording order and earlier
 * recordings are never overwritten. local_time may be NULL when the clock is not set.
 */
int PDM_Next_Record_Path(const char *base_name,
                         const struct tm *local_time,
                         char *file_path,
                         size_t file_path_size);

/* Capture rate and which mics go into recordings; call once at boot. */
int PDM_Init(uint32_t sample_rate, pdm_mics_t record_mics);

int PDM_Record_Start(const char *file_path);
int PDM_Record_Stop(void);  /* returns the recording result, incl. write errors */
bool PDM_Is_Recording(void);

int PDM_Loopback_Start(void);
int PDM_Loopback_Stop(void);
bool PDM_Is_Loopback_Active(void);

int PDM_Stream_Start(pdm_stream_sink_t sink, uint16_t frames_per_packet);
int PDM_Stream_Stop(void);
bool PDM_Is_Streaming(void);

uint32_t PDM_Capture_Sample_Rate(void);

#endif /* PDM_H */
