# OpenGUT v4 / FYPv1

**Designed:** October – December 2026 (final revision `via045`, 2 Dec 2026) · **Tool:** KiCad 9 · **Status:** ordered from JLCPCB, December 2026; firmware not written yet

The final-year-project board, also called **FYPv1**. A new platform: a Fanstel BT40F (nRF5340) module, an nPM1300 PMIC with LiPo charging over USB-C, four PDM microphones through an ADAU7002 PDM-to-I2S converter, and a BMI270 IMU, on a 44 × 44 mm 4-layer board.

<p align="center">
  <img src="Images/FYPv1_render_top.png" width="48%"/>
  <img src="Images/FYPv1_render_bottom.png" width="48%"/>
</p>

## On the board
| Block | Part |
|---|---|
| MCU + Bluetooth LE | Fanstel **BT40F** (Nordic nRF5340, PCB antenna) |
| Power | Nordic **nPM1300** PMIC: LiPo charger, two bucks (3.0 V system, 3.0 V switched SD rail); USB-C input; slide switch |
| Microphones | 4 × LinkMEMS LMD4030T261 PDM (MK1–MK4) |
| Audio interface | Analog Devices **ADAU7002** PDM → I2S |
| IMU | Bosch **BMI270** (I2C) |
| Storage | microSD (Hirose DM3AT) |
| Protection | USBLC6-2 ESD on USB |
| User interface | RESET and SHIP/WAKE buttons, power / charge / error LEDs |
| Programming | 10-pin 1.27 mm SWD header (JS1) |

## Files
| Folder | Content |
|---|---|
| [`KiCad/`](KiCad) | Open **`FYP_v1.kicad_pro`** in KiCad 9. Hierarchical sheets: `MCU`, `Power_Management`, `Sensing_Circuit`, `IMU`, `Debugging_Circuit`. Project libraries: `FYP_v1_custom.kicad_sym`, `FYP_v1.pretty/`, `FYP_v1.3dshapes/`. `scripts/` regenerates the JLC files |
| [`Fabrication/`](Fabrication) | The JLCPCB order: `FYPv1_Gerber_JLC.zip`, `FYPv1_BOM_JLC.csv`, `FYPv1_CPL_JLC.csv`, and **[`JLC_ORDER_NOTES.txt`](Fabrication/JLC_ORDER_NOTES.txt)** |
| [`Docs/`](Docs) | Schematic PDF, 3D model (`FYPv1.step`), [flashing and bring-up guide](Docs/FLASHING_GUIDELINES.txt), [enclosure guidelines](Docs/ENCLOSURE_GUIDELINES.txt), schematic specification |

## Ordering (summary of the order notes)
- 4 layers, 1.6 mm, JLC04161H-7628 stack-up, **ENIG** finish.
- **Epoxy-filled and capped vias (POFV) are required**: about 57 vias sit inside SMD pads.
- Assembly on both sides; ask JLC to reflow the bottom side first (the BT40F allows only one reflow).
- BT40F and nPM1300 are often not stocked at LCSC: use global sourcing or consign them.

## Firmware
Not written yet. The nRF5340 is a different chip from the nRF52840 on v1–v3, so the board needs its own build target (board files + sysbuild, with the nPM1300 driver). [`Docs/FLASHING_GUIDELINES.txt`](Docs/FLASHING_GUIDELINES.txt) covers the first power-up checks, unlocking the chip and the debugger wiring.

## Enclosure
Not designed yet; [`Docs/ENCLOSURE_GUIDELINES.txt`](Docs/ENCLOSURE_GUIDELINES.txt) lists the board outline, mounting holes and keep-outs for it.
