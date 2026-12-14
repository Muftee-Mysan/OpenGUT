#ifndef I2S_TX_MEM_H
#define I2S_TX_MEM_H

#include <stddef.h>
#include <stdint.h>

#include <zephyr/kernel.h>

/*
 * One block of RAM for the I2S output (DAC) buffers, shared by loopback,
 * SD playback and phone playback: only one of them runs at a time. Each
 * initialises its own slab on this memory right before i2s_configure().
 * Saves about 20 KB, which the bowel-sound classifier needs.
 */

/* Size of the shared memory: loopback's 4 blocks of 100 ms stereo at 16 kHz.
 * Each user checks with BUILD_ASSERT that its blocks fit. */
#define I2S_TX_MEM_BYTES 25600U

/* Builds `slab` (count blocks of block_size bytes) on the shared memory.
 * -EBUSY if another user's slab still has blocks out (its I2S has not
 * given them back yet), -ENOMEM if it does not fit. */
int I2s_Tx_Slab_Init(struct k_mem_slab *slab, size_t block_size, uint32_t count);

#endif /* I2S_TX_MEM_H */
