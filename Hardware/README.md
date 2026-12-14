# OpenGUT Hardware

Every OpenGUT board revision, from the first prototype to the current FYP board. Each version has its own folder with the editable design, the files to order it, and documentation.

| | v1 | v2 | v3 (current) | v4 / FYPv1 |
|---|---|---|---|---|
| **Designed** | Feb 2026 | May – Jun 2026 | Jun 2026 | Oct – Dec 2026 |
| **Tool** | Altium Designer | KiCad 9 | Altium Designer | KiCad 9 |
| **MCU** | Fanstel BT840F (nRF52840) | BT840F (nRF52840) | BT840F (nRF52840) | Fanstel **BT40F (nRF5340)** |
| **Microphones** | 2 × CMM-4030DB PDM | 2 × SPH0641LU4H-1 PDM | 2 × SPH0641LU4H-1 PDM | 4 × LMD4030T261 PDM, ADAU7002 PDM→I2S |
| **Audio out** | PCM5102A → 3-way screw terminal | PCM5102A → 3.5 mm jack | PCM5102A → 3.5 mm jack | none (sensing only) |
| **IMU** | – | BHI360 | BHI360 | BMI270 |
| **Power** | JST-PH battery, LT1763 2.5 V LDO | JST-PH battery, LT1763 3.3 V + 1.8 V | JST-PH battery, LT1763 3.3 V + 1.8 V | LiPo + USB-C, **nPM1300** PMIC (charger) |
| **PCB** | 4-layer | 2-layer | 4-layer | 4-layer, 44 × 44 mm, ENIG |
| **Firmware** | last: [v1.1.0](https://github.com/Muftee-Mysan/OpenGUT/releases/tag/v1.1.0) `board-v1` (untested) | last: [v1.1.0](https://github.com/Muftee-Mysan/OpenGUT/releases/tag/v1.1.0) `board-v2` | [current](../Firmware#which-file-for-which-board) `board-v3` | not yet written |
| **Enclosure** | [v1-v2](../Enclosure/v1-v2) | [v1-v2](../Enclosure/v1-v2) | [v3](../Enclosure/v3) | guidelines only |
| **Status** | Retired | Working | **In use** | Ordered from JLCPCB (Dec 2026) |
| **Folder** | [`v1/`](v1) | [`v2/`](v2) | [`v3/`](v3) | [`v4-FYPv1/`](v4-FYPv1) |

<p align="center">
  <img src="v1/Images/OpenGUT-v1_annotated.jpg" width="24%"/>
  <img src="v2/Images/OpenGUT-v2_render_top.png" width="24%"/>
  <img src="v3/Images/OpenGUT-v3_pcb_in_case_2.jpg" width="24%"/>
  <img src="v4-FYPv1/Images/FYPv1_render_top.png" width="24%"/>
  <br/>
  <em>v1 (annotated render), v2 (render), v3 (assembled) and v4 / FYPv1 (render).</em>
</p>

> **v1, v2 and v3 have different pin maps.** Flash the firmware file made for your board. From firmware 1.2.0 (IMU support) only v3 is supported; v1 and v2 stay on [v1.1.0](https://github.com/Muftee-Mysan/OpenGUT/releases/tag/v1.1.0), whose README compares all three pin maps ([v1.1.0 pin maps](https://github.com/Muftee-Mysan/OpenGUT/blob/v1.1.0/Firmware/README.md#5-pin-maps)).

## Folder layout

Every version folder follows the same layout:

```
vN/
├── README.md       what is on the board, how to open, order and flash it
├── Altium/ or KiCad/   editable design (schematic, PCB, libraries)
├── Fabrication/    files to upload to JLCPCB: Gerber zip, BOM, pick-and-place (CPL)
├── Docs/           schematic and PCB PDFs, 3D model (STEP), BOM
└── Images/         photos and renders
```

## Ordering a board from JLCPCB

1. Open the version's `Fabrication/` folder.
2. On [jlcpcb.com](https://jlcpcb.com), **Order now** → upload the `*_Gerber*.zip`. The layer count and board size are read from the Gerbers.
3. For assembled boards, turn on **PCB Assembly** and upload the BOM and CPL files (v3 and v4 / FYPv1 have them).
4. Check each part's rotation in JLC's placement preview before paying.
5. Version-specific settings (via filling, finish, parts JLC does not stock) are in that version's README. For v4 / FYPv1, read [`JLC_ORDER_NOTES.txt`](v4-FYPv1/Fabrication/JLC_ORDER_NOTES.txt) first.

## Component libraries

The Altium projects (v1, v3) include the manufacturer libraries they use: the BT840F module library (`OpenGUT_BT840F.IntLib`), the Molex DM3CS microSD socket, LT1763 regulator, CMM-4030 microphone and, for v3, the audio jack, PDM microphone, SD card and switch libraries in `Components/`. These come from the manufacturers and SnapMagic (SnapEDA); each keeps its original `License.txt` where one was supplied. The KiCad projects (v2, v4 / FYPv1) carry their footprints and 3D models in the project folder.
