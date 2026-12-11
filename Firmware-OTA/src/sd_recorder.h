#ifndef SD_RECORDER_H
#define SD_RECORDER_H

#include <stdbool.h>
#include <stddef.h>

#include "audio_capture.h"

/*
 * Records the microphones to WAV files on the SD card, in the REC folder:
 *   REC/20261212_014233.WAV   date and time, once the app has set the clock
 *   REC/REC_0001.WAV          numbered, if the clock isn't set
 * (16-bit stereo, AUDIO_SAMPLE_RATE_HZ).
 * Needs long file names: CONFIG_FS_FATFS_LFN=y.
 *
 * The WAV header is updated every few seconds, so a file stays playable up
 * to the last update even if the power is cut mid-recording.
 *
 * Only built on boards whose devicetree has the SD card (fstab node ffs1);
 * elsewhere every call returns -ENOTSUP.
 */

/* Mount point of the card, e.g. "/SD:". */
#define SD_MOUNT_POINT   "/SD:"
#define SD_REC_FOLDER    "REC"

/* Mounts the card if it isn't yet. Returns 0 or -ENODEV / -ENOTSUP. */
int sd_card_mount(void);

/* Opens a new file and writes the header. name_out (optional) receives
 * the path relative to the card, e.g. "REC/20261212_014233.WAV".
 * Returns 0 or -errno (-ENODEV: no card or it can't be mounted). */
int sd_recorder_start(char *name_out, size_t name_len);

/* Appends one block. Returns 0 or -errno (card full, removed, ...). */
int sd_recorder_write(const struct audio_block *blk);

/* Finishes the header and closes the file. Safe to call when idle.
 * bytes_out (optional): size of the finished file. */
int sd_recorder_stop(uint32_t *bytes_out);

bool sd_recorder_active(void);

#endif /* SD_RECORDER_H */
