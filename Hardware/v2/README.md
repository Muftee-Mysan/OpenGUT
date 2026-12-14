# OpenGUT v2

**Designed:** May – June 2026 (added to the project on 5 Jun 2026) · **Tool:** KiCad 9 · **Status:** working, last supported firmware v1.1.0 (Dec 2026)

A KiCad redesign of v1 that adds a BHI360 IMU (for motion-noise cancellation), replaces the screw terminal with a 3.5 mm audio jack, and moves to a 2-layer board. In early notes and firmware this board is also called **v1.5**.

<p align="center">
  <img src="Images/OpenGUT-v2_render_top.png" width="48%"/>
  <img src="Images/OpenGUT-v2_render_bottom.png" width="48%"/>
</p>

## On the board
| Block | Part |
|---|---|
| MCU + Bluetooth LE | Fanstel BT840F (nRF52840) |
| Microphones | 2 × SPH0641LU4H-1 PDM MEMS: MK1 body, MK2 ambient |
| Storage | microSD (Molex 104031-0811), SPI, with card-detect |
| Audio out | PCM5102A I2S DAC → 3.5 mm jack (CUI SJ-3524-SMT) |
| IMU | Bosch BHI360 (I2C), not used by the v1.1.0 firmware (IMU support starts with 1.2.0, v3 only) |
| Power | JST-PH 2-pin battery connector, slide switch, LT1763 LDOs (3.3 V, 1.8 V) |
| User interface | MODE, START/STOP and RESET buttons, 4 mode LEDs + power LED |
| Programming | 10-pin 1.27 mm SWD header (labelled DEBUG OUT on the silkscreen) |

## Files
| Folder | Content |
|---|---|
| [`KiCad/`](KiCad) | Open **`OpenGUT.kicad_pro`** in KiCad 9. `PCM510X DAC/` is the DAC sub-design |
| [`Fabrication/`](Fabrication) | `OpenGUT-v2_Gerber.zip` (2 layers), `OpenGUT-v2_BOM.csv` |
| [`Docs/`](Docs) | Schematic PDF, PCB PDF, 3D model (`OpenGUT-v2.step`) |
| [`Images/`](Images) | KiCad 3D renders |

## Firmware
v2 is no longer supported by new firmware. Use **`OpenGUT-Firmware-v1.1.0-board-v2.hex`** from release [v1.1.0](https://github.com/Muftee-Mysan/OpenGUT/releases/tag/v1.1.0), the last one for this board. It is built with [`Firmware/boards/opengut_v2.overlay`](https://github.com/Muftee-Mysan/OpenGUT/blob/v1.1.0/Firmware/boards/opengut_v2.overlay) (in the `v1.1.0` tag). Tested on a v2 board on 11 Dec 2026.

| Function | Pins |
|---|---|
| Switches | P1.02 Switch 1 (MODE), P1.10 Switch 2 (START/STOP) |
| LEDs | P1.14 LED 1, P1.13 LED 2, P1.12 LED 3, P1.11 LED 4 |
| SD card | P0.07 SCK, P1.06 MOSI, P1.05 MISO, P1.04 CS, P1.07 card detect |
| I2S DAC | P0.12 BCLK, P0.20 LRCLK, P0.21 SDOUT, P1.09 MCLK |
| PDM mics | P1.08 CLOCK, P1.03 DATA |
| IMU | P0.26 SDA, P0.27 SCL, P0.05 INT, P1.15 RESET |

## Enclosure
[`Enclosure/v1-v2`](../../Enclosure/v1-v2): top cover, bottom cover and skin-contact cone.
