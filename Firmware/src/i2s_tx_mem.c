#include "i2s_tx_mem.h"

#include <errno.h>

static uint8_t __aligned(4) tx_mem[I2S_TX_MEM_BYTES];
static struct k_mem_slab *owner;
static K_MUTEX_DEFINE(tx_mem_lock);

int I2s_Tx_Slab_Init(struct k_mem_slab *slab, size_t block_size, uint32_t count)
{
    int ret = 0;

    if ((block_size % 4U) != 0U || (block_size * count) > sizeof(tx_mem)) {
        return -ENOMEM;
    }

    (void)k_mutex_lock(&tx_mem_lock, K_FOREVER);
    if ((owner != NULL) && (k_mem_slab_num_used_get(owner) != 0U)) {
        ret = -EBUSY; /* never pull memory from under a running DMA */
    } else {
        ret = k_mem_slab_init(slab, tx_mem, block_size, count);
        if (ret == 0) {
            owner = slab;
        }
    }
    k_mutex_unlock(&tx_mem_lock);
    return ret;
}
