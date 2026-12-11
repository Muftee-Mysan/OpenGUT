# Schematic Recreation Spec — nRF52840 (BT40F) Audio/IMU Logger Board

Source: `schematics.pdf` (Altium export, 6 pages, author Muftee Mysan, dated 10/21/2026).
Goal: recreate the exact same schematic in KiCad (8 or 9) as a hierarchical project.

Every connection below was read pin-by-pin from the drawings. "NC" = pin explicitly marked no-connect (draw a KiCad no-connect flag). "Dangling" = pin left unconnected in the original without an NC flag (reproduce as-is, add NC flag if you want ERC clean).

---

## 0. Instructions for Claude Code

1. Create a KiCad project `board.kicad_pro` with a root sheet and 5 hierarchical sub-sheets:
   `MCU.kicad_sch`, `Power_Management.kicad_sch`, `Debugging_Circuit.kicad_sch`, `IMU.kicad_sch`, `Sensing_Circuit.kicad_sch`. Paper size A4 for all.
2. The original top sheet has 5 sheet symbols with **no sheet pins**. All inter-sheet connectivity is through global names. Reproduce this with:
   - **Power symbols** (global) for: `GND`, `3V0`, `3V0_SD`, `VDD`, `VBAT`, `VSYS`, `VBUS`, `VBUSOUT`.
   - **Global labels** for every other net that appears on more than one sheet (see §2).
   - Local labels only for nets confined to one sheet (`SW1`, `SW2`, `AMB_PDM_CLK`, `AMB_PDM_DAT`, `CC1`, `CC2`, `USB_DP`, `USB_DN` are inter-sheet → use global labels for the USB/CC ones; `SW1`/`SW2`/`AMB_*` local).
3. Use standard KiCad library symbols where noted; create custom symbols (in a project library `board_custom.kicad_sym`) for parts marked **CUSTOM**, using exactly the pin numbers/names listed here.
4. Keep the reference designators and values exactly as listed. Keep functional block grouping with graphic rectangles + text titles as named in each sheet section.
5. After generating, run ERC and produce a netlist; compare it to §8 (net list) to verify.

---

## 1. Hierarchy

| Sheet symbol name   | File                  | Contents |
|---|---|---|
| U_MCU               | MCU.SchDoc            | BT40F module (U1), SWD connector, local decoupling, I2C pull-ups |
| U_Power_Management  | Power_Management.SchDoc | nPM1300 PMIC, USB-C, ESD, LiPo connector, power switch, power LED |
| U_Debugging_Circuit | Debugging_Circuit.SchDoc | 4 user LEDs, 2 buttons, reset button, 15 test points |
| U_IMU               | IMU.SchDoc            | BMI270 IMU |
| U_Sensing_Circuit   | Sensing_Circuit.SchDoc | 4 MEMS mics, ADAU7002 PDM→I2S, microSD socket |

---

## 2. Global nets (appear on multiple sheets)

Power: `GND`, `3V0`, `3V0_SD`, `VDD`, `VBAT`, `VSYS`, `VBUS`, `VBUSOUT`

Signals: `nRESET`, `SWCLK`, `SWDIO`, `SWO`, `I2C_SDA`, `I2C_SCL`, `IMU_INT1`, `IMU_INT2`, `PMIC_INT`, `PMIC_POF`, `UART_TX`, `UART_RX`, `I2S_BCLK`, `I2S_LRCK`, `I2S_SDIN`, `PDM_CLK`, `PDM_DIN`, `SD_MOSI`, `SD_MISO`, `SD_SCK`, `SD_CS`, `SD_CD`, `LED1`, `LED2`, `LED3`, `LED4`, `BTN1`, `BTN2`, `USB_DP`, `USB_DN`

⚠️ Label mismatch in original: the MCU sheet labels P1.12 as **`PMIC_P0F`** (zero), the PMIC sheet uses **`PMIC_POF`** (letter O). In Altium these would NOT connect. See §9 — default: use `PMIC_POF` on both sheets (intended design). If an exact (bug-for-bug) copy is wanted, keep `PMIC_P0F` on the MCU sheet.

---

## 3. Sheet: MCU

### Blocks: "BT40F MCU", "SWD Connector"

### U1 — BT40F (Fanstel nRF52840 module) — **CUSTOM symbol**
Value: `BT40F`. Pin numbers are the module's pad names (mix of numeric and letter+digit).

| Pin | Name | Net |
|---|---|---|
| 14 | RESET (active low, overbar) | nRESET |
| 15 | SWDCLK | SWCLK |
| 16 | SWDIO | SWDIO |
| 5 | P0.04/AIN0 | NC |
| 6 | P0.05/AIN1 | NC |
| A1 | P0.06/AIN2 | NC |
| A2 | P0.07/AIN3 | NC |
| C6 | P0.25/AIN4 | NC |
| D1 | P0.26/AIN5 | NC |
| D2 | P0.27/AIN6 | NC |
| D3 | P0.28/AIN7 | NC |
| 7 | P0.02/NFC1 | NC |
| 8 | P0.03/NFC2 | NC |
| 11 | P0.09/MOSI | SD_MOSI |
| E6 | P0.10/MISO | SD_MISO |
| A3 | P0.08/SCK | SD_SCK |
| F3 | P0.18/CSN | NC |
| B5 | P0.12/DCX | SD_CS |
| B2 | P0.17/SCK | NC |
| B6 | P0.13/IO0 | NC |
| B3 | P0.14/IO1 | NC |
| B4 | P0.15/IO2 | NC |
| A4 | P0.16/IO3 | NC |
| F6 | VBUS | node "U1_VBUS" (see passives: C1, R9) |
| 9 | VDD | VDD |
| F4 | VDDH | VDD (tied to pin 9) |
| 12 | P0.11 | SWO |
| B1 | P0.19 | PMIC_INT |
| C2 | P0.21 | NC |
| C5 | P0.20 | UART_TX |
| D5 | P0.22 | UART_RX |
| C4 | P0.23 | I2S_BCLK |
| C3 | P0.24 | I2S_LRCK |
| D4 | P0.29 | I2S_SDIN |
| 13 | P0.30 | BTN2 |
| C1 | P0.31 | IMU_INT1 |
| A5 | P1.00 | node → R12 pin1 (R12 pin2 = PDM_CLK) |
| D6 | P1.01 | PDM_DIN |
| 1 | P1.02 | I2C_SDA |
| 2 | P1.03 | I2C_SCL |
| E0 | P1.04 | IMU_INT2 |
| E1 | P1.05 | SD_CD |
| E2 | P1.06 | LED1 |
| E3 | P1.07 | LED2 |
| A6 | P1.08 | NC |
| Z0 | P1.09 | LED3 |
| Z1 | P1.10 | LED4 |
| Z2 | P1.11 | BTN1 |
| Z3 | P1.12 | PMIC_POF (drawn as `PMIC_P0F`, see §2) |
| Z4 | P1.13 | NC |
| Z5 | P1.14 | NC |
| Z6 | P1.15 | NC |
| E4 | D+ | USB_DP |
| E5 | D- | USB_DN |
| 3 | NC | NC |
| 4 | NC | NC |
| F5 | NC | NC |
| 10 | VSS | GND |
| A0 | VSS | GND |
| B0 | VSS | GND |
| C0 | VSS | GND |
| D0 | VSS | GND |
| H0 | GND | GND |
| H1 | GND | GND |
| H2 | GND | GND |
| H3 | GND | GND |

Symbol layout (as drawn): left side top→bottom: RESET, SWDCLK, SWDIO, gap, P0.04…P0.28 (AIN0–7), gap, NFC1, NFC2, gap, MOSI, MISO, gap, P0.08/SCK, P0.18/CSN, P0.12/DCX, P0.17/SCK, gap, IO0–IO3. Right side top→bottom: VBUS, VDD, VDDH, gap, P0.11, P0.19, P0.21, P0.20, P0.22, P0.23, P0.24, P0.29, P0.30, P0.31, P1.00…P1.15, gap, D+, D-, gap, NC×3, gap, VSS×5, GND×4.

### Passives on MCU sheet
| Ref | Value | Pin 1 | Pin 2 | Notes |
|---|---|---|---|---|
| C1 | 4.7uF | U1_VBUS (U1.F6) | GND | VBUS decoupling |
| R9 | 4.7 (Ω) | U1_VBUS (U1.F6) | VBUSOUT | series R from PMIC VBUSOUT |
| R8 | 0 (Ω) | VDD | 3V0 | jumper 3V0 → VDD |
| C12 | 47uF | GND | VDD | (pin 2 at top/VDD) |
| C13 | 0.1uF | VDD | GND | |
| C14 | 10uF | VDD | GND | |
| R12 | 33 (Ω) | U1.A5 (P1.00) | PDM_CLK | series termination |
| R10 | 4.7k | I2C_SDA | 3V0 | pull-up |
| R11 | 4.7k | I2C_SCL | 3V0 | pull-up |

### JS1 — SWD connector, 2×5 1.27 mm (Cortex Debug 10-pin)
Symbol: `Connector_Generic:Conn_02x05_Odd_Even` (pin 1 drawn square).

| Pin | Net |
|---|---|
| 1 | VDD |
| 2 | SWDIO |
| 3 | GND |
| 4 | SWCLK |
| 5 | GND |
| 6 | SWO |
| 7 | NC |
| 8 | NC |
| 9 | GND |
| 10 | nRESET |

---

## 4. Sheet: Power_Management

### Blocks: "LiPo Battery", "Power LED", "ESD Protection", "Power Management IC (PMIC)", "USB Connector"

### IC1 — nPM1300-QEAA-R7 (Nordic PMIC, QFN-32 + EP) — **CUSTOM symbol** (or use one from Nordic/SnapEDA)
| Pin | Name | Net |
|---|---|---|
| 1 | VOUT1 | 3V0_SD |
| 2 | PVSS1 | GND |
| 3 | SW1 | SW1 (local) |
| 4 | PVDD | VSYS |
| 5 | SW2 | SW2 (local) |
| 6 | PVSS2 | GND |
| 7 | GPIO0 | PMIC_INT |
| 8 | GPIO1 | PMIC_POF |
| 9 | GPIO2 | node → R3 pin (R3 other pin = nRESET) |
| 10 | GPIO3 | NC |
| 11 | GPIO4 | NC |
| 12 | VDDIO | 3V0 |
| 13 | SDA | I2C_SDA |
| 14 | SCL | I2C_SCL |
| 15 | SHPHLD | SHPHLD (local; to ship-hold button) |
| 16 | VSET2 | node → R2 pin1 |
| 17 | VSET1 | GND |
| 18 | NTC | GND |
| 19 | VBAT | VBAT |
| 20 | VSYS | VSYS |
| 21 | VBUS | VBUS |
| 22 | VBUSOUT | VBUSOUT |
| 23 | CC1 | CC1 |
| 24 | CC2 | CC2 |
| 25 | LED0 | node → D3 pin1 |
| 26 | LED1 | node → D2 pin1 |
| 27 | LED2 | NC |
| 28 | LSIN1/VINLDO1 | GND |
| 29 | LSOUT1/VOUTLDO1 | GND |
| 30 | LSIN2/VINLDO2 | GND |
| 31 | LSOUT2/VOUTLDO2 | GND |
| 32 | VOUT2 | 3V0 |
| 33 | AVSS (exposed pad) | GND |

Symbol layout: pins 1–8 left, 9–16 bottom, 17–24 right (bottom→top), 25–33 top (right→left).

### Passives / parts around IC1
| Ref | Value | Pin 1 | Pin 2 | Notes |
|---|---|---|---|---|
| C3 | 10uF | GND (PVSS1 node) | 3V0_SD | BUCK1 output cap |
| L1 | 2.2uH (drawn "2.2uF" – typo) | 3V0_SD | SW1 | BUCK1 inductor |
| L2 | 2.2uH (drawn "2.2uF" – typo) | 3V0 | SW2 | BUCK2 inductor |
| C7 | 10uF | 3V0 | GND | BUCK2 output cap |
| C4 | 10uF | VSYS | GND | PVDD input |
| C5 | 10uF | VSYS | GND | PVDD input |
| C6 | 10uF | VSYS | GND | PVDD input |
| C8 | 2.2uF | VBAT | GND | |
| C9 | 1uF | VBUS | GND | |
| C10 | 1uF | VBUSOUT | GND | |
| C11 | 100nF | GND | 3V0 | VDDIO decoupling |
| R2 | 150k | IC1.16 (VSET2) | GND | |
| R3 | 0 (Ω) | IC1.9 (GPIO2) | nRESET | |
| D2 | GREEN LED | IC1.26 (LED1) — cathode | VSYS — anode | charging indicator |
| D3 | RED LED | IC1.25 (LED0) — cathode | VSYS — anode | error indicator |

Values as printed: inductors are labelled `2.2uF` in the original; electrically they are inductors (L1/L2). Use value `2.2uH` unless an exact text copy is needed.

### Ship-hold button (designator hidden in original; label text "SHPHLD") — suggest ref **SW4**
4-pin tactile switch (`Switch:SW_Push_Dual` / `SW_MEC_5G` style, pins 1-2 one side, 3-4 other).
| Pin | Net |
|---|---|
| 1 | SHPHLD (IC1.15) |
| 2 | GND |
| 3 | dangling |
| 4 | dangling |
(Switch contacts between the 1/3 side and 2/4 side.)

### LiPo Battery block
**J1** — 2-pin battery connector (`Connector_Generic:Conn_01x02`, e.g. JST-PH)
| Pin | Net |
|---|---|
| 1 | node → slide switch pin 2 |
| 2 | GND |

**Slide switch** (SPDT, label text "OFF | ON1", designator not visible) — suggest ref **SW5**, symbol `Switch:SW_SPDT`
| Pin | Net |
|---|---|
| 2 (common) | J1.1 |
| 1 (ON throw) | VBAT |
| 3 (OFF throw) | NC |

| Ref | Value | Pin 1 | Pin 2 |
|---|---|---|---|
| C2 | 4.7uF | VBAT | GND |

### Power LED block
| Ref | Value | Pin 1 | Pin 2 | Notes |
|---|---|---|---|---|
| R1 | 150 (Ω) | VDD | node → P1.2 | |
| P1 | POWER LED (LED) | GND — cathode | R1 — anode | designator is literally "P1" |

### ESD Protection block
**D1 — PRTR5V0U2X** (`Power_Protection:PRTR5V0U2X` exists in KiCad lib)
| Pin | Name | Net |
|---|---|---|
| 1 | GND | GND |
| 2 | I/O_1 | USB_DP |
| 3 | I/O_2 | USB_DN |
| 4 | VCC | VBUS |

### USB Connector block
**J2 — USB4105-GF-A** (GCT USB-C 2.0 receptacle) — **CUSTOM symbol** with these pins (or `Connector:USB_C_Receptacle_USB2.0_16P` remapped)
| Pin | Name | Net |
|---|---|---|
| A4_B9 | VBUS | VBUS |
| B4_A9 | VBUS | VBUS |
| A5 | CC1 | CC1 |
| A6 | DP1 | USB_DP |
| A7 | DN1 | USB_DN |
| A8 | SBU1 | dangling |
| B5 | CC2 | CC2 |
| B6 | DP2 | USB_DP |
| B7 | DN2 | USB_DN |
| B8 | SBU2 | dangling |
| A1_B12 | GND | GND |
| B1_A12 | GND | GND |
| SH1 | SHELL_GND | GND |
| SH2 | SHELL_GND | GND |
| SH3 | SHELL_GND | GND |
| SH4 | SHELL_GND | GND |

No CC pull-down resistors on the board (nPM1300 CC pins handle detection directly).

---

## 5. Sheet: Debugging_Circuit

### Blocks: "LEDS", "Switches", "RESET SWITCH", "Test Points"

### LEDs (cathode pin 1 → GND, anode pin 2 → resistor → MCU)
| LED | Colour | Pin1 (K) | Pin2 (A) | Resistor | R value | R other end |
|---|---|---|---|---|---|---|
| D4 | RED | GND | R4 | R4 | 590 Ω | LED1 |
| D5 | YELLOW | GND | R5 | R5 | 750 Ω | LED2 |
| D6 | ORANGE | GND | R6.2 | R6 | 1k | LED3 (R6.1) |
| D7 | GREEN | GND | R7.2 | R7 | 680 Ω | LED4 (R7.1) |

### Buttons (4-pin tactile, same symbol as SW4)
| Ref | Pin 1 | Pin 2 | Pin 3 | Pin 4 |
|---|---|---|---|---|
| SW1 | dangling | dangling | BTN1 | GND |
| SW2 | dangling | dangling | BTN2 | GND |
| SW3 (RESET SWITCH) | nRESET | GND | dangling | dangling |

(No external pull-ups on BTN1/BTN2/nRESET — internal pull-ups assumed.)

### Test points (`Connector:TestPoint`, 1 pin each)
| Ref | Net | | Ref | Net | | Ref | Net |
|---|---|---|---|---|---|---|---|
| TP1 | VBAT | | TP2 | GND | | TP3 | I2S_SDIN |
| TP4 | VSYS | | TP5 | PDM_CLK | | TP6 | I2C_SDA |
| TP7 | 3V0 | | TP8 | PDM_DIN | | TP9 | I2C_SCL |
| TP10 | 3V0_SD | | TP11 | VDD | | TP12 | I2S_BCLK |
| TP13 | UART_TX | | TP14 | UART_RX | | TP15 | I2S_LRCK |

Layout: 3 columns × 5 rows in the order above (column 1 = TP1,4,7,10,13; column 2 = TP2,5,8,11,14; column 3 = TP3,6,9,12,15).

---

## 6. Sheet: IMU

### Block: "BMI270 IMU"

### IC2 — BMI270 (Bosch, LGA-14) — **CUSTOM symbol** if not in lib
| Pin | Name | Net |
|---|---|---|
| 1 | SDO | GND (I2C address 0x68) |
| 2 | ASDX | 3V0 |
| 3 | ASCX | 3V0 |
| 4 | INT1 | IMU_INT1 |
| 5 | VDDIO | 3V0 |
| 6 | GNDIO | GND |
| 7 | GND | GND |
| 8 | VDD | 3V0 |
| 9 | INT2 | IMU_INT2 |
| 10 | OCSB | NC |
| 11 | OSDO | NC |
| 12 | CSB | 3V0 (selects I2C mode) |
| 13 | SCX | I2C_SCL |
| 14 | SDX | I2C_SDA |

Symbol layout: 1–4 left, 5–7 bottom, 8–11 right (bottom→top), 12–14 top (right→left).

| Ref | Value | Pin 1 | Pin 2 | Notes |
|---|---|---|---|---|
| C15 | 100nF | GND | 3V0 | at VDD (pin 8) |
| C16 | 100nF | GND | 3V0 | at VDDIO (pin 5) |

---

## 7. Sheet: Sensing_Circuit

### Blocks: "PDM TO I2S SAMPLER", "PDM MICS", "I2S MICS", "SD CARD READER"

### IC3 — ADAU7002ACBZ-R7 (WLCSP-8) — **CUSTOM symbol**
| Pin | Name | Net |
|---|---|---|
| D2 | CONFIG | 3V0 |
| D1 | IOVDD | 3V0 |
| C2 | LRCLK | I2S_LRCK |
| C1 | GND | GND |
| B2 | BCLK | I2S_BCLK |
| B1 | SDATA | I2S_SDIN |
| A2 | PDM_CLK | node → R14 |
| A1 | PDM_DAT | AMB_PDM_DAT |

| Ref | Value | Pin 1 | Pin 2 | Notes |
|---|---|---|---|---|
| C17 | 100nF | GND | 3V0 | IOVDD decoupling |
| R14 | 33 Ω | IC3.A2 (PDM_CLK) | AMB_PDM_CLK | series termination |
| R13 | 100k | GND | I2S_SDIN | pull-down on SDATA |

### MEMS microphones — CMM-4030DT-26154-TR (CUI), **CUSTOM symbol**
Pinout (all four identical): 1 VDD, 2 L/R, 3 CLOCK, 4 DATA, 5 GND_1, 6 GND_2, 7 GND_3, 8 GND_4.

"PDM MICS" block (stereo pair directly on MCU PDM bus):
| Ref | VDD (1) | L/R (2) | CLOCK (3) | DATA (4) | 5–8 |
|---|---|---|---|---|---|
| MK1 | 3V0 | 3V0 | PDM_CLK | PDM_DIN | GND |
| MK2 | 3V0 | GND | PDM_CLK | PDM_DIN | GND |

"I2S MICS" block (stereo pair into ADAU7002):
| Ref | VDD (1) | L/R (2) | CLOCK (3) | DATA (4) | 5–8 |
|---|---|---|---|---|---|
| MK4 | 3V0 | 3V0 | AMB_PDM_CLK | AMB_PDM_DAT | GND |
| MK3 | 3V0 | GND | AMB_PDM_CLK | AMB_PDM_DAT | GND |

Decoupling (one per mic):
| Ref | Value | Pin 1 | Pin 2 | For |
|---|---|---|---|---|
| C18 | 100nF | GND | 3V0 | MK1 |
| C19 | 100nF | GND | 3V0 | MK2 |
| C20 | 100nF | GND | 3V0 | MK4 |
| C21 | 100nF | GND | 3V0 | MK3 |

### J3 — DM3AT-SF-PEJM5(40) (Hirose microSD, push-push) — **CUSTOM symbol**
| Pin | Name | Net |
|---|---|---|
| 1 | DAT2 | node → R17 pin2 (pull-up only) |
| 2 | CD/DAT3 | SD_CS |
| 3 | CMD | SD_MOSI |
| 4 | VDD | 3V0_SD |
| 5 | CLK | SD_SCK |
| 6 | VSS | GND |
| 7 | DAT0 | SD_MISO |
| 8 | DAT1 | node → R16 pin2 (pull-up only) |
| 9 | B (card-detect switch) | SD_CD |
| 10 | A (card-detect switch) | GND |
| 11 | MNT 1 | GND |
| 12 | MNT 2 | GND |
| 13 | MNT 3 | GND |
| 14 | MNT 4 | GND |

| Ref | Value | Pin 1 | Pin 2 | Function |
|---|---|---|---|---|
| R17 | 47k | 3V0_SD | J3.1 (DAT2) | pull-up |
| R18 | 47k | 3V0_SD | SD_CS | pull-up |
| R19 | 47k | 3V0_SD | SD_MOSI | pull-up |
| R15 | 47k | 3V0_SD | SD_MISO | pull-up |
| R16 | 47k | 3V0_SD | J3.8 (DAT1) | pull-up |
| C22 | 10uF | GND | 3V0_SD | SD supply bulk |
| C23 | 100nF | GND | 3V0_SD | SD supply decoupling |

(SD_CD has no external pull-up — MCU internal pull-up assumed.)

---

## 8. Complete net list (for verification)

| Net | Connections |
|---|---|
| GND | U1.10, U1.A0, U1.B0, U1.C0, U1.D0, U1.H0–H3; JS1.3, .5, .9; C1.2, C12.1, C13.2, C14.2; IC1.2, .6, .17, .18, .28, .29, .30, .31, .33; C2.2, C3.1, C4.2, C5.2, C6.2, C7.2, C8.2, C9.2, C10.2, C11.1; R2.2; J1.2; SW4.2; P1.1; D1.1; J2.A1_B12, B1_A12, SH1–SH4; D4.1, D5.1, D6.1, D7.1; SW1.4, SW2.4, SW3.2; TP2; IC2.1, .6, .7; C15.1, C16.1; IC3.C1; C17.1, R13.1; MK1–4 pins 5–8; MK2.2, MK3.2; C18–C21 pin 1; J3.6, .10, .11–.14; C22.1, C23.1 |
| 3V0 | R8.2; R10.2, R11.2; IC1.12, IC1.32; L2.1; C7.1; C11.2; TP7; IC2.2, .3, .5, .8, .12; C15.2, C16.2; IC3.D1, IC3.D2; C17.2; MK1.1, MK1.2, MK2.1, MK3.1, MK4.1, MK4.2; C18–C21 pin 2 |
| 3V0_SD | IC1.1; L1.1; C3.2; TP10; J3.4; R15.1, R16.1, R17.1, R18.1, R19.1; C22.2, C23.2 |
| VDD | U1.9, U1.F4; R8.1; C12.2, C13.1, C14.1; JS1.1; R1.1; TP11 |
| VBAT | IC1.19; C8.1; SW5.1; C2.1; TP1 |
| VSYS | IC1.4, IC1.20; C4.1, C5.1, C6.1; D2.2, D3.2; TP4 |
| VBUS | IC1.21; C9.1; D1.4; J2.A4_B9, J2.B4_A9 |
| VBUSOUT | IC1.22; C10.1; R9.2 |
| U1_VBUS (unnamed) | U1.F6; C1.1; R9.1 |
| SW1 | IC1.3; L1.2 |
| SW2 | IC1.5; L2.2 |
| CC1 | IC1.23; J2.A5 |
| CC2 | IC1.24; J2.B5 |
| USB_DP | U1.E4; D1.2; J2.A6, J2.B6 |
| USB_DN | U1.E5; D1.3; J2.A7, J2.B7 |
| nRESET | U1.14; JS1.10; R3.2; SW3.1 |
| SWCLK | U1.15; JS1.4 |
| SWDIO | U1.16; JS1.2 |
| SWO | U1.12; JS1.6 |
| I2C_SDA | U1.1; R10.1; IC1.13; IC2.14; TP6 |
| I2C_SCL | U1.2; R11.1; IC1.14; IC2.13; TP9 |
| IMU_INT1 | U1.C1; IC2.4 |
| IMU_INT2 | U1.E0; IC2.9 |
| PMIC_INT | U1.B1; IC1.7 |
| PMIC_POF | U1.Z3; IC1.8 (see §2 mismatch) |
| SHPHLD | IC1.15; SW4.1 |
| UART_TX | U1.C5; TP13 |
| UART_RX | U1.D5; TP14 |
| I2S_BCLK | U1.C4; IC3.B2; TP12 |
| I2S_LRCK | U1.C3; IC3.C2; TP15 |
| I2S_SDIN | U1.D4; IC3.B1; R13.2; TP3 |
| PDM_CLK | R12.2; MK1.3; MK2.3; TP5 |
| (unnamed) | U1.A5; R12.1 |
| PDM_DIN | U1.D6; MK1.4; MK2.4; TP8 |
| AMB_PDM_CLK | R14.2; MK3.3; MK4.3 |
| (unnamed) | IC3.A2; R14.1 |
| AMB_PDM_DAT | IC3.A1; MK3.4; MK4.4 |
| SD_MOSI | U1.11; J3.3; R19.2 |
| SD_MISO | U1.E6; J3.7; R15.2 |
| SD_SCK | U1.A3; J3.5 |
| SD_CS | U1.B5; J3.2; R18.2 |
| SD_CD | U1.E1; J3.9 |
| (unnamed) | J3.1; R17.2 |
| (unnamed) | J3.8; R16.2 |
| LED1 | U1.E2; R4 |
| LED2 | U1.E3; R5 |
| LED3 | U1.Z0; R6.1 |
| LED4 | U1.Z1; R7.1 |
| (unnamed ×4) | R4–D4.2, R5–D5.2, R6.2–D6.2, R7.2–D7.2 |
| BTN1 | U1.Z2; SW1.3 |
| BTN2 | U1.13; SW2.3 |
| (unnamed) | IC1.9; R3.1 |
| (unnamed) | IC1.16; R2.1 |
| (unnamed) | IC1.25; D3.1 |
| (unnamed) | IC1.26; D2.1 |
| (unnamed) | J1.1; SW5.2 |
| (unnamed) | R1.2; P1.2 |

---

## 9. BOM summary

| Ref(s) | Qty | Value / Part |
|---|---|---|
| U1 | 1 | BT40F (Fanstel nRF52840 module) |
| IC1 | 1 | NPM1300-QEAA-R7 |
| IC2 | 1 | BMI270 |
| IC3 | 1 | ADAU7002ACBZ-R7 |
| MK1–MK4 | 4 | CMM-4030DT-26154-TR |
| D1 | 1 | PRTR5V0U2X |
| J1 | 1 | 2-pin LiPo connector |
| J2 | 1 | USB4105-GF-A |
| J3 | 1 | DM3AT-SF-PEJM5(40) |
| JS1 | 1 | 2×5 1.27 mm SWD header |
| L1, L2 | 2 | 2.2uH |
| D2, D7 | 2 | Green LED |
| D3, D4 | 2 | Red LED |
| D5 | 1 | Yellow LED |
| D6 | 1 | Orange LED |
| P1 | 1 | Power LED |
| SW1, SW2, SW3, (SW4 SHPHLD) | 4 | 4-pin tactile switch |
| (SW5) | 1 | SPDT slide switch |
| TP1–TP15 | 15 | Test point |
| R1 | 1 | 150 |
| R2 | 1 | 150k |
| R3, R8 | 2 | 0 |
| R4 | 1 | 590 |
| R5 | 1 | 750 |
| R6 | 1 | 1k |
| R7 | 1 | 680 |
| R9 | 1 | 4.7 |
| R10, R11 | 2 | 4.7k |
| R12, R14 | 2 | 33 |
| R13 | 1 | 100k |
| R15–R19 | 5 | 47k |
| C1, C2 | 2 | 4.7uF |
| C3–C7, C14, C22 | 7 | 10uF |
| C8 | 1 | 2.2uF |
| C9, C10 | 2 | 1uF |
| C11, C15–C21, C23 | 9 | 100nF |
| C12 | 1 | 47uF |
| C13 | 1 | 0.1uF |

---

## 10. Ambiguities and observations in the original (decide before generating)

1. **`PMIC_P0F` vs `PMIC_POF`** label mismatch (MCU vs PMIC sheet). Default in this spec: unify as `PMIC_POF`.
2. **L1/L2 values printed as "2.2uF"** — they are inductors; use 2.2uH.
3. **Missing designators**: the SHPHLD tactile switch and the OFF/ON slide switch have no visible ref. Suggested SW4 and SW5.
4. **Power LED designator "P1"** is non-standard (KiCad will accept it; rename to D8 if preferred).
5. **C19 (MK2 decoupling)**: the wire at C19 pin 1 appears to have a small visual gap in the PDF. Treated as connected to GND; verify against the original Altium file if available.
6. **SWO on P0.11**: on the nRF52840 the hardware serial-trace output (TRACEDATA0/SWO) is normally P1.00, which this design uses for PDM_CLK. Worth double-checking against the nRF52840 datasheet if SWO tracing matters. Reproduced as drawn.
7. **NTC tied to GND** on the nPM1300: no battery thermistor fitted, so the NTC function must be disabled in PMIC firmware configuration. Reproduced as drawn.
8. Tactile switches have 2 unused pins drawn dangling (no NC flag); add NC flags in KiCad for clean ERC.
