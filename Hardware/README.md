# OpenGUT Hardware

- [`PCB/`](PCB): Altium Designer project of the **OpenGUT_BT840F** board
- [`Enclosure Design Files/`](Enclosure%20Design%20Files): 3D-printable casing and skin-contact cone (SolidWorks + STL)
- [`Images/`](Images): pictures used in this guide

---

## PCB (OpenGUT_BT840F)

<p align="center">
  <img src="Images/PCB.jpg" width="400"/>
</p>

### What is on the board
| Block | Part | Notes |
|---|---|---|
| MCU + Bluetooth LE | Fanstel **BT840F** (nRF52840) module | Integrated antenna, 32 MHz crystal |
| Microphones | 2 × **SPH0641LU4H-1** PDM MEMS | MK1 = **ambient** (left channel), MK2 = **body** / gut (right channel); shared clock and data line |
| Storage | microSD socket (Molex 104031-0811), SPI | With card-detect switch |
| Audio out | **PCM5102A** I2S DAC → 3.5 mm jack (SJ-3524) | Drives the haptic actuator or headphones |
| IMU | **BHI360** (I2C) | Fitted, not used by the firmware yet |
| Power | Battery connector (JST PH 2-pin), slide switch, 2 × LT1763 LDOs (3.0 V CPVDD, 1.8 V) | The nRF52840 runs in normal-voltage mode from CPVDD (solder bridges SB1 + SB3) |
| User interface | 2 push buttons (MODE, START/STOP), RESET button, 4 LEDs + power LED | |
| Programming | 10-pin 1.27 mm SWD header (Debug In) | Flash with an nRF52840 DK, see [`../Firmware/README.md`](../Firmware/README.md) |

The GPIO pin map is in [`../Firmware/README.md`](../Firmware/README.md#5-pin-map-opengut_bt840f-v3).

### Design files
Open **`PCB/OpenGUT.PrjPcb`** in Altium Designer. The project contains:

| File | Sheet / content |
|---|---|
| `BT840F_SoC.SchDoc` | Top sheet: BT840F module and connections to the other sheets |
| `Sensing_Circuit.SchDoc` | PDM microphones and microSD card |
| `Actuator_Circuit.SchDoc` | PCM5102A DAC and audio jack |
| `Power_SupplyandFlashing.SchDoc` | Battery, power switch, LDOs, SWD header |
| `Debugging_Circuit.SchDoc` | LEDs and buttons |
| `IMU.SchDoc` | BHI360 IMU |
| `OpenGUT.PcbDoc` | PCB layout |
| `OpenGUT_BT840F.BomDoc` | Bill of materials (Altium ActiveBOM) |
| `*.OutJob` | Output jobs for Gerbers, drill files, BOM and schematic PDFs |

**Component libraries are not included.** Several symbols and footprints come from SnapMagic (SnapEDA) and other vendors, whose licences allow sharing board designs that use them, but not the library files on their own. Altium keeps every placed part inside the schematic and PCB documents, so the design opens and builds normally; the project panel will just list the library files as missing. To edit a part, re-download it from the vendor (e.g. SnapMagic) or use *Design → Make Schematic/PCB Library* to extract it from the design.

### Manufacturing
Run the output job `OpenGUT_BT840F.OutJob` in Altium to generate the Gerbers, drill files and BOM for a PCB fab and assembler (e.g. JLCPCB).

---

## Enclosure Design & Assembly Guide

### Overview
The enclosure consists of three 3D-printable components that house the electronics and provide a skin interface.

### Components

**Top Casing** – Protective upper shell
<p align="center">
  <img src="Images/TopCover.png" width="400"/>
</p>

**Bottom Casing** – Structural base for internal components
<p align="center">
  <img src="Images/BottomCover.png" width="400"/>
</p>

**Conical Interface** – Skin-contact interface
<p align="center">
  <img src="Images/Cone.png" width="400"/>
</p>

### Assembly Instructions

#### 1. Diaphragm Attachment
Attach a standard Littmann diaphragm directly to the cone.
[Example Littmann diaphragm][littmann]

<p align="center">
  <img src="Images/Litmann.jpg" width="400"/>
</p>

#### 2. PCB & Casing Integration
- Screw the PCB into the mounting points on the bottom casing
- Secure the cone to the bottom casing using hot glue

<p align="center">
  <img src="Images/Assembly.png" width="400"/>
</p>

- Attach the top casing using the lip-and-groove mechanism

#### 3. Final Inspection
Ensure all components are securely fitted and properly aligned before use.

[littmann]: https://www.ebay.com/itm/366332360002
