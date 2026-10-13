#ifndef BLE_H
#define BLE_H

#include <stdbool.h>
#include <stdint.h>

/*
 * OpenGUT GATT service (128-bit UUIDs 4f47000x-7e2b-4c5e-9b3a-2d6f70656e47),
 * documented in Firmware/README.md:
 *   0002 Audio    notify  live 4 kHz stereo stream
 *   0003 Control  write   [opcode][request id][arguments]
 *   0004 Status   read/notify  device state (protocol version 2)
 *   0005 Response notify  [opcode][request id][result][payload]
 *   0006 Audio In write without response: phone -> DAC stream (phone_stream.h)
 */

int Ble_Init(void);
bool Ble_Is_Connected(void);

/* Push the Status characteristic now (after a mode or file change). */
void Ble_Notify_Status(void);

/* Phone stream flow control: give the phone more credits, report underruns. */
void Ble_Send_Phone_Credits(uint16_t credits, uint16_t underruns);

#endif /* BLE_H */
