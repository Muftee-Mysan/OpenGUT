# OpenGUT v1

**Designed:** February 2026 (Gerbers generated 27 Feb 2026) · **Tool:** Altium Designer · **Status:** retired

The first OpenGUT board: a Fanstel BT840F (nRF52840) module with two PDM microphones (body and ambient), a microSD card, and a PCM5102A DAC driving a screw-terminal actuator output. Used for the first recordings and the April 2026 firmware.

<p align="center">
  <img src="Images/OpenGUT-v1_annotated.jpg" width="600"/>
</p>

## On the board
| Block | Part |
|---|---|
| MCU + Bluetooth LE | Fanstel BT840F (nRF52840) |
| Microphones | 2 × Same Sky CMM-4030DB PDM MEMS ("Gutmic" body + ambient) |
| Storage | microSD (Molex 104031-0811), SPI |
| Audio out | PCM5102A I2S DAC → Würth 3-way screw terminal (J3) |
| Power | JST-PH 2-pin battery connector, slide switch, LT1763 2.5 V LDO |
| User interface | 5 tactile switches: MODE, START/STOP, 2 spare, RESET; 4 green mode LEDs + red power LED |
| Programming | 10-pin 1.27 mm SWD header |

## Files
| Folder | Content |
|---|---|
| [`Altium/`](Altium) | Open **`OpenGUT.PrjPcb`**. Layout: `OpenGUTv1.PcbDoc`. Includes the part libraries |
| [`Fabrication/`](Fabrication) | `OpenGUT-v1_Gerber.zip`: Gerbers and drill files, 4 layers |
| [`Docs/`](Docs) | Schematic PDF, PCB PDF, BOM PDF, 3D model (`OpenGUT-v1.step`) |

## Firmware
v1 is no longer supported by new firmware. Use **`OpenGUT-Firmware-v1.1.0-board-v1.hex`** from release [v1.1.0](https://github.com/Muftee-Mysan/OpenGUT/releases/tag/v1.1.0), the last one for this board. It is built with [`Firmware/boards/opengut_v1.overlay`](https://github.com/Muftee-Mysan/OpenGUT/blob/v1.1.0/Firmware/boards/opengut_v1.overlay) (in the `v1.1.0` tag).

> The v1 build of the current firmware has **not been tested on a v1 board yet**. Its pins come from the firmware that ran on v1 in April 2026 ([`Firmware/archive/2026-04_button-based`](../../Firmware/archive/2026-04_button-based)).

| Function | Pins |
|---|---|
| Switches | P1.06 Switch 1 (MODE), P0.28 Switch 2 (START/STOP) |
| LEDs | P1.14 LED 1, P1.13 LED 2, P1.12 LED 3, P1.11 LED 4 |
| SD card | P0.14 SCK, P0.27 MOSI, P0.26 MISO, P0.16 CS |
| I2S DAC | P0.12 BCLK, P0.20 LRCLK, P0.15 SDOUT (no MCLK) |
| PDM mics | P0.21 CLOCK, P1.08 DATA |

## Enclosure
[`Enclosure/v1-v2`](../../Enclosure/v1-v2): top cover, bottom cover and skin-contact cone.
