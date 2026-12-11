#ifndef TEST_AUDIO_H
#define TEST_AUDIO_H

#include <stdbool.h>
#include <stdint.h>

#define TEST_AUDIO_WAV_PATH "/SD:/test.wav"

typedef bool (*test_audio_stop_cb_t)(void *context);

int test_audio_play_sine(uint32_t duration_seconds);
int test_audio_play_wav(const char *path, uint32_t duration_seconds);
int test_audio_record_pdm_until(test_audio_stop_cb_t stop_cb, void *context);
int test_audio_live_monitor_until(test_audio_stop_cb_t stop_cb, void *context);

#endif
