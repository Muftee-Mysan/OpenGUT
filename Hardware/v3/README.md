# OpenGUT v3 (OpenGUT_BT840F)

**Designed:** June 2026 (JLCPCB order files 5 Jun 2026) · **Tool:** Altium Designer · **Status:** current board, used with firmware v1.0.0+ and the OpenGUT Live app; the only board supported from firmware 1.2.0

The board the current firmware and app are developed on. Same blocks as v2, redrawn in Altium on a 4-layer board, with a new pin map and a JLCPCB assembly BOM.

<p align="center">
  <img src="Images/OpenGUT-v3_pcb_in_case_2.jpg" width="45%"/>
  <img src="Images/OpenGUT-v3_pcb_in_case_1.jpg" width="45%"/>
  <br/>
  <em>Assembled v3 board in the v3 case, with a LiPo cell and a microSD card fitted.</em>
</p>

## On the board
| Block | Part | Notes |
|---|---|---|
| MCU + Bluetooth LE | Fanstel **BT840F** (nRF52840) | Integrated antenna, 32 MHz crystal |
| Microphones | 2 × **SPH0641LU4H-1** PDM MEMS | MK1 = ambient (left channel), MK2 = body (right channel); shared clock and data |
| Storage | microSD (Molex 104031-0811), SPI | With card-detect switch |
| Audio out | **PCM5102A** I2S DAC → 3.5 mm jack (SJ-3524-SMT-BE) | Drives the haptic actuator or headphones |
| IMU | **BHI360** (I2C, address 0x28) | Recorded with every WAV from firmware 1.2.0 (`_imu.csv`); calibrate once per board with [`Software/imu_viewer`](../../Software/imu_viewer) |
| Power | JST-PH 2-pin battery, slide switch, 2 × LT1763 LDOs (3.3 V, 1.8 V) | No DC/DC inductors: the firmware keeps the nRF52840 regulators in LDO mode |
| User interface | MODE, START/STOP, RESET buttons; 4 LEDs (green, blue, yellow, orange) + red power LED | |
| Programming | 10-pin 1.27 mm SWD header (Debug In) | |

## Files
| Folder | Content |
|---|---|
| [`Altium/`](Altium) | Open **`OpenGUT.PrjPcb`**. Includes the part libraries (`Components/`, `DM3CS_SF/`, `LT1763CDE_3_PBF/`, `*.IntLib`, `*.SchLib`, `*.PcbLib`) |
| [`Fabrication/`](Fabrication) | The JLCPCB order: `OpenGUT-v3_Gerber_JLC.zip`, `OpenGUT-v3_BOM_JLC.xlsx`, `OpenGUT-v3_CPL_JLC.xlsx` |
| [`Docs/`](Docs) | [Schematic PDF](Docs/OpenGUT-v3_Schematics.pdf) (6 sheets), 3D model (`OpenGUT-v3.step`), full BOM (`OpenGUT-v3_BOM.xlsx`) |

Schematic sheets in `Altium/`:

| File | Content |
|---|---|
| `BT840F_SoC.SchDoc` | Top sheet: BT840F module |
| `Sensing_Circuit.SchDoc` | PDM microphones and microSD |
| `Actuator_Circuit.SchDoc` | PCM5102A DAC and audio jack |
| `Power_SupplyandFlashing.SchDoc` | Battery, power switch, LDOs, SWD header |
| `Debugging_Circuit.SchDoc` | LEDs and buttons |
| `IMU.SchDoc` | BHI360 |
| `OpenGUT.PcbDoc` | PCB layout |
| `*.OutJob` | Output jobs for Gerbers, drill, BOM and PDFs |

## Ordering
Upload the three files in `Fabrication/` to JLCPCB (PCB + Assembly). The microphones (MK1, MK2) and the solder jumpers (SB1–SB3) have no JLC part number: source the mics separately or hand-solder them, and close the jumpers as described in the schematic.

## Firmware
Use **`OpenGUT-Firmware-vX.Y.Z-board-v3.hex`** from the [releases](https://github.com/Muftee-Mysan/OpenGUT/releases). It is the default build of [`Firmware/`](../../Firmware); its pin map is in [`Firmware/README.md`](../../Firmware/README.md#5-pin-map-v3).

## Enclosure
[`Enclosure/v3`](../../Enclosure/v3): two-part case (top and bottom).
