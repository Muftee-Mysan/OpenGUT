#ifndef PLAYBACK_H
#define PLAYBACK_H

#include <stdbool.h>
#include <stdint.h>

typedef bool (*playback_stop_cb_t)(void *context);

int Playback_Init(void);
int Playback_Play_Wav_Until(const char *file_path, playback_stop_cb_t stop_cb, void *context);

/* Progress of the current or last SD playback, 0-1000. */
uint16_t Playback_Progress_Permille(void);

#endif /* PLAYBACK_H */
