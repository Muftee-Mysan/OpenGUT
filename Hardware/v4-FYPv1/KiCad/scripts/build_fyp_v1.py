"""Generate the FYP_v1 KiCad project from schematic_spec_for_kicad.md.

Run:  python scripts/build_fyp_v1.py
Re-running overwrites the generated .kicad_sch / .kicad_sym / footprint files.
"""
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kicadgen as k  # noqa: E402
from kicadgen import Q  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
NAME = "FYP_v1"
LIB = "FYP_v1"
ROOT_UUID = k.uid("root", NAME)

P = k.Project(NAME, ROOT_UUID, LIB)

# --------------------------------------------------------------------------
# Nets
# --------------------------------------------------------------------------
STOCK_POWER = {"GND": "power:GND", "VDD": "power:VDD", "VBUS": "power:VBUS"}
CUSTOM_POWER = ["3V0", "3V0_SD", "VBAT", "VSYS", "VBUSOUT"]
P.power_nets = dict(STOCK_POWER)
P.power_nets.update({n: f"{LIB}:{n}" for n in CUSTOM_POWER})
P.global_nets = set("""nRESET SWCLK SWDIO SWO I2C_SDA I2C_SCL IMU_INT1 IMU_INT2 PMIC_INT PMIC_POF
UART_TX UART_RX I2S_BCLK I2S_LRCK I2S_SDIN PDM_CLK PDM_DIN SD_MOSI SD_MISO SD_SCK SD_CS SD_CD
LED1 LED2 LED3 LED4 BTN1 BTN2 USB_DP USB_DN""".split())
POS_POWER = set(P.power_nets) - {"GND"}

# --------------------------------------------------------------------------
# Parts: footprints / MPNs
# --------------------------------------------------------------------------
FP_R = "Resistor_SMD:R_0603_1608Metric"
FP_C = "Capacitor_SMD:C_0603_1608Metric"
FP_LED = "LED_SMD:LED_0603_1608Metric"

R_MPN = {  # Yageo RC0603 series, 1 % thick film (0R: jumper)
    "0": "RC0603JR-070RL", "4.7": "RC0603FR-074R7L", "33": "RC0603FR-0733RL",
    "150": "RC0603FR-07150RL", "590": "RC0603FR-07590RL", "680": "RC0603FR-07680RL",
    "750": "RC0603FR-07750RL", "1k": "RC0603FR-071KL", "4.7k": "RC0603FR-074K7L",
    "47k": "RC0603FR-0747KL", "100k": "RC0603FR-07100KL", "150k": "RC0603FR-07150KL",
}
C_MPN = {  # 0603 MLCCs, all Active + in stock at Digi-Key on 2026-10-21
    "100nF": ("CC0603KRX7R7BB104", "100nF 16V X7R", "Yageo"),
    "0.1uF": ("CC0603KRX7R7BB104", "100nF 16V X7R", "Yageo"),
    "1uF": ("CL10A105KA8NNNC", "1uF 25V X5R", "Samsung Electro-Mechanics"),
    "2.2uF": ("TMK107ABJ225KA-T", "2.2uF 25V X5R", "Taiyo Yuden"),
    "4.7uF": ("GRM188R61E475KE11D", "4.7uF 25V X5R", "Murata"),
    "10uF": ("TMK107BBJ106MA-T", "10uF 25V X5R", "Taiyo Yuden"),
    "47uF": ("C0603B476M007T", "47uF 6.3V X5R", "Holy Stone"),
}
LED_MPN = {  # Lite-On LTST-C191 (0603)
    "GREEN": "LTST-C191KGKT", "RED": "LTST-C191KRKT", "YELLOW": "LTST-C191KSKT",
    "ORANGE": "LTST-C191KFKT",
}


def fields(fp, mpn, mfr, ds="", desc=""):
    f = {"Footprint": fp, "MPN": mpn, "Manufacturer": mfr}
    if ds:
        f["Datasheet"] = ds
    if desc:
        f["Description"] = desc
    return f


# --------------------------------------------------------------------------
# Custom symbols
# --------------------------------------------------------------------------
def pin(num, name, t="bidirectional"):
    return (num, name, t)


PI, PO, PW, PS, NC_ = "power_in", "power_out", "bidirectional", "passive", "no_connect"

bt40f = k.ic_symbol(
    "BT40F", "U", "BT40F",
    left=[pin("14", "~{RESET}", "input"), pin("15", "SWDCLK", "input"), pin("16", "SWDIO"), None,
          pin("5", "P0.04/AIN0"), pin("6", "P0.05/AIN1"), pin("A1", "P0.06/AIN2"), pin("A2", "P0.07/AIN3"),
          pin("C6", "P0.25/AIN4"), pin("D1", "P0.26/AIN5"), pin("D2", "P0.27/AIN6"), pin("D3", "P0.28/AIN7"),
          None, pin("7", "P0.02/NFC1"), pin("8", "P0.03/NFC2"), None,
          pin("11", "P0.09/MOSI"), pin("E6", "P0.10/MISO"), None,
          pin("A3", "P0.08/SCK"), pin("F3", "P0.18/CSN"), pin("B5", "P0.12/DCX"), pin("B2", "P0.17/SCK"), None,
          pin("B6", "P0.13/IO0"), pin("B3", "P0.14/IO1"), pin("B4", "P0.15/IO2"), pin("A4", "P0.16/IO3")],
    right=[pin("F6", "VBUS", PI), None, pin("9", "VDD", PI), pin("F4", "VDDH", PI), None,
           pin("12", "P0.11"), pin("B1", "P0.19"), pin("C2", "P0.21"), pin("C5", "P0.20"), pin("D5", "P0.22"),
           pin("C4", "P0.23"), pin("C3", "P0.24"), pin("D4", "P0.29"), pin("13", "P0.30"), pin("C1", "P0.31"),
           pin("A5", "P1.00"), pin("D6", "P1.01"), pin("1", "P1.02"), pin("2", "P1.03"), pin("E0", "P1.04"),
           pin("E1", "P1.05"), pin("E2", "P1.06"), pin("E3", "P1.07"), pin("A6", "P1.08"), pin("Z0", "P1.09"),
           pin("Z1", "P1.10"), pin("Z2", "P1.11"), pin("Z3", "P1.12"), pin("Z4", "P1.13"), pin("Z5", "P1.14"),
           pin("Z6", "P1.15"), None, pin("E4", "D+"), pin("E5", "D-"), None,
           pin("3", "NC", NC_), pin("4", "NC", NC_), pin("F5", "NC", NC_), None,
           pin("10", "VSS", PI), pin("A0", "VSS", PI), pin("B0", "VSS", PI), pin("C0", "VSS", PI),
           pin("D0", "VSS", PI), pin("H0", "GND", PI), pin("H1", "GND", PI), pin("H2", "GND", PI),
           pin("H3", "GND", PI)],
    footprint=f"{LIB}:XCVR_BT40F",
    datasheet="https://www.fanstel.com/bt40f-nrf5340",
    description="Fanstel BT40F BLE 5.3 module, nRF5340, PCB trace antenna")

npm1300 = k.ic_symbol(
    "nPM1300-QEAA", "IC", "NPM1300-QEAA-R7",
    left=[pin("1", "VOUT1", PO), pin("2", "PVSS1", PI), pin("3", "SW1", PS), pin("4", "PVDD", PI),
          pin("5", "SW2", PS), pin("6", "PVSS2", PI), pin("7", "GPIO0"), pin("8", "GPIO1")],
    bottom=[pin("9", "GPIO2"), pin("10", "GPIO3"), pin("11", "GPIO4"), pin("12", "VDDIO", PI),
            pin("13", "SDA"), pin("14", "SCL", "input"), pin("15", "SHPHLD", "input"), pin("16", "VSET2", PS)],
    right=[pin("24", "CC2", PS), pin("23", "CC1", PS), pin("22", "VBUSOUT", PO), pin("21", "VBUS", PI),
           pin("20", "VSYS", PO), pin("19", "VBAT", PI), pin("18", "NTC", PS), pin("17", "VSET1", PS)],
    top=[pin("33", "AVSS", PI), pin("32", "VOUT2", PO), pin("31", "LSOUT2/VOUTLDO2", PS),
         pin("30", "LSIN2/VINLDO2", PS), pin("29", "LSOUT1/VOUTLDO1", PS), pin("28", "LSIN1/VINLDO1", PS),
         pin("27", "LED2", PS), pin("26", "LED1", PS), pin("25", "LED0", PS)],
    tb_pitch=5.08, min_size=(60.96, 0),
    footprint="Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm",
    datasheet="https://docs.nordicsemi.com/bundle/ps_npm1300/page/keyfeatures_html5.html",
    description="Nordic nPM1300 PMIC: Li-ion charger, 2x BUCK, 2x LDO/load switch, QFN-32")

bmi270 = k.ic_symbol(
    "BMI270", "IC", "BMI270",
    left=[pin("1", "SDO", "input"), pin("2", "ASDX", PS), pin("3", "ASCX", PS), pin("4", "INT1")],
    bottom=[pin("5", "VDDIO", PI), pin("6", "GNDIO", PI), pin("7", "GND", PI)],
    right=[pin("11", "OSDO"), pin("10", "OCSB", "input"), pin("9", "INT2"), pin("8", "VDD", PI)],
    top=[pin("14", "SDX"), pin("13", "SCX", "input"), pin("12", "CSB", "input")],
    tb_pitch=5.08, min_size=(30.48, 22.86),
    footprint="Package_LGA:Bosch_LGA-14_3x2.5mm_P0.5mm",
    datasheet="https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bmi270-ds000.pdf",
    description="Bosch BMI270 6-axis IMU, LGA-14")

adau7002 = k.ic_symbol(
    "ADAU7002", "IC", "ADAU7002ACBZ-R7",
    left=[pin("A1", "PDM_DAT", "input"), pin("A2", "PDM_CLK", "output"), None, pin("D2", "CONFIG", "input")],
    right=[pin("B2", "BCLK", "input"), pin("C2", "LRCLK", "input"), None, pin("B1", "SDATA", "output")],
    top=[pin("D1", "IOVDD", PI)],
    bottom=[pin("C1", "GND", PI)],
    footprint=f"{LIB}:ADAU7002_WLCSP-8_1.56x0.76mm_P0.4mm",
    datasheet="https://www.analog.com/media/en/technical-documentation/data-sheets/ADAU7002.pdf",
    description="ADAU7002 stereo PDM to I2S/TDM converter, WLCSP-8")

cmm4030 = k.ic_symbol(
    "CMM-4030DT-26154", "MK", "CMM-4030DT-26154-TR",
    left=[pin("1", "VDD", PI), pin("2", "L/R", "input")],
    right=[pin("3", "CLOCK", "input"), pin("4", "DATA", "tri_state")],
    bottom=[pin("5", "GND", PI), pin("6", "GND", PI), pin("7", "GND", PI), pin("8", "GND", PI)],
    footprint=f"{LIB}:CUI_CMM-4030DT-26154-TR",
    datasheet="https://www.sameskydevices.com/product/resource/cmm-4030dt-26154-tr.pdf",
    description="Same Sky (CUI) PDM MEMS microphone, top port, 4x3 mm")

dm3at = k.ic_symbol(
    "DM3AT-SF-PEJM5", "J", "DM3AT-SF-PEJM5(40)",
    left=[pin("1", "DAT2", PS), pin("2", "CD/DAT3", PS), pin("3", "CMD", PS), pin("4", "VDD", PS),
          pin("5", "CLK", PS), pin("6", "VSS", PS), pin("7", "DAT0", PS), pin("8", "DAT1", PS)],
    right=[pin("9", "DET_B", PS), pin("10", "DET_A", PS)],
    bottom=[pin("11", "SHIELD", PS)],
    footprint="Connector_Card:microSD_HC_Hirose_DM3AT-SF-PEJM5",
    datasheet="https://www.hirose.com/product/document?clcode=CL0609-0031-0-00&productname=DM3AT-SF-PEJM5(40)",
    description="Hirose microSD socket, push-push, card detect")

for s in (bt40f, npm1300, bmi270, adau7002, cmm4030, dm3at):
    P.custom_symbols[str(s[1])] = s
for n in CUSTOM_POWER:
    P.custom_symbols[n] = k.power_symbol(n)


# --------------------------------------------------------------------------
# Helpers for 2-pin parts
# --------------------------------------------------------------------------
def two_pin(sh, ref, kind, value, at, n1, n2, horizontal=None, f=None):
    lib = {"R": "Device:R", "C": "Device:C", "L": "Device:L"}[kind]
    if f is None:
        if kind == "R":
            f = fields(FP_R, R_MPN[value], "Yageo", desc=f"{value} 1% 0603 resistor")
        elif kind == "C":
            mpn, d, mfr = C_MPN[value]
            f = fields(FP_C, mpn, mfr, desc=d + " 0603 MLCC")
    p1_pow, p2_pow = n1 in P.power_nets, n2 in P.power_nets
    if horizontal is None:
        horizontal = (not p1_pow and not p2_pow) or (n1 in POS_POWER and n2 in POS_POWER)
    if horizontal:
        rot = 90
    elif n1 == "GND" or (n2 in POS_POWER and n1 not in POS_POWER):
        rot = 180
    else:
        rot = 0
    disp = value + ("Ω" if kind == "R" and value[-1].isdigit() else "")
    sh.place(ref, lib, disp, at, {"1": n1, "2": n2}, rot=rot, fields=f)


def led(sh, ref, colour, at, k_net, a_net, value=None):
    f = fields(FP_LED, LED_MPN[colour], "Lite-On", desc=f"{colour.title()} LED 0603")
    sh.place(ref, "Device:LED", value or f"{colour} LED", at, {"1": k_net, "2": a_net}, rot=90, fields=f)


# ==========================================================================
# Sheet: MCU
# ==========================================================================
mcu = k.Sheet(P, "U_MCU", "MCU.kicad_sch", "MCU - BT40F (nRF5340) module", 2)
mcu.block("BT40F MCU", 30.48, 22.86, 205.74, 162.56)
U1_NETS = {
    "14": "nRESET", "15": "SWCLK", "16": "SWDIO",
    "5": "NC", "6": "NC", "A1": "NC", "A2": "NC", "C6": "NC", "D1": "NC", "D2": "NC", "D3": "NC",
    "7": "NC", "8": "NC", "11": "SD_MOSI", "E6": "SD_MISO", "A3": "SD_SCK", "F3": "NC", "B5": "SD_CS",
    "B2": "NC", "B6": "NC", "B3": "NC", "B4": "NC", "A4": "NC",
    "F6": "U1_VBUS", "9": "VDD", "F4": "VDD",
    "12": "SWO", "B1": "PMIC_INT", "C2": "NC", "C5": "UART_TX", "D5": "UART_RX", "C4": "I2S_BCLK",
    "C3": "I2S_LRCK", "D4": "I2S_SDIN", "13": "BTN2", "C1": "IMU_INT1", "A5": "MCU_PDM_CLK",
    "D6": "PDM_DIN", "1": "I2C_SDA", "2": "I2C_SCL", "E0": "IMU_INT2", "E1": "SD_CD", "E2": "LED1",
    "E3": "LED2", "A6": "NC", "Z0": "LED3", "Z1": "LED4", "Z2": "BTN1", "Z3": "PMIC_POF",
    "Z4": "NC", "Z5": "NC", "Z6": "NC", "E4": "USB_DP", "E5": "USB_DN", "3": "NC", "4": "NC", "F5": "NC",
    "10": "GND", "A0": "GND", "B0": "GND", "C0": "GND", "D0": "GND",
    "H0": "GND", "H1": "GND", "H2": "GND", "H3": "GND",
}
mcu.place("U1", f"{LIB}:BT40F", "BT40F", (88.9, 96.52), U1_NETS,
          fields=fields(f"{LIB}:XCVR_BT40F", "BT40F", "Fanstel"))

# supply / decoupling (top-right of block)
mcu.text("Module VBUS (USB detect)", (137.16, 33.02))
two_pin(mcu, "R9", "R", "4.7", (142.24, 48.26), "U1_VBUS", "VBUSOUT")
two_pin(mcu, "C1", "C", "4.7uF", (154.94, 48.26), "U1_VBUS", "GND")
mcu.pwr_flag("U1_VBUS", (142.24, 66.04), d=(1, 0))

mcu.text("VDD = 3V0 (R8 jumper) + bulk/decoupling", (137.16, 76.2))
two_pin(mcu, "R8", "R", "0", (147.32, 88.9), "VDD", "3V0")
two_pin(mcu, "C12", "C", "47uF", (167.64, 91.44), "GND", "VDD")
two_pin(mcu, "C13", "C", "0.1uF", (180.34, 91.44), "VDD", "GND")
two_pin(mcu, "C14", "C", "10uF", (193.04, 91.44), "VDD", "GND")
mcu.pwr_flag("VDD", (190.5, 76.2), d=(1, 0))

mcu.text("PDM clock series termination", (137.16, 106.68))
two_pin(mcu, "R12", "R", "33", (154.94, 114.3), "MCU_PDM_CLK", "PDM_CLK")

mcu.text("I2C pull-ups", (137.16, 127))
two_pin(mcu, "R10", "R", "4.7k", (147.32, 142.24), "I2C_SDA", "3V0")
two_pin(mcu, "R11", "R", "4.7k", (167.64, 142.24), "I2C_SCL", "3V0")

mcu.block("SWD Connector", 213.36, 22.86, 284.48, 76.2)
mcu.place("JS1", "Connector_Generic:Conn_02x05_Odd_Even", "SWD 2x5 1.27mm", (246.38, 48.26),
          {"1": "VDD", "2": "SWDIO", "3": "GND", "4": "SWCLK", "5": "GND", "6": "SWO",
           "7": "NC", "8": "NC", "9": "GND", "10": "nRESET"},
          fields=fields("Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical_SMD",
                        "FTSH-105-01-L-DV-K", "Samtec", desc="ARM Cortex 10-pin debug header"))
mcu.text("NOTE: P0.11 = TRACEDATA0 on nRF5340 (SWO OK).\n"
         "PMIC_P0F label in original unified to PMIC_POF.", (213.36, 88.9))

# ==========================================================================
# Sheet: Power_Management
# ==========================================================================
pwr = k.Sheet(P, "U_Power_Management", "Power_Management.kicad_sch", "Power management - nPM1300 PMIC, USB-C, LiPo", 3)

pwr.block("Power Management IC (PMIC)", 22.86, 20.32, 175.26, 142.24)
IC1_NETS = {
    "1": "3V0_SD", "2": "GND", "3": "SW1", "4": "VSYS", "5": "SW2", "6": "GND", "7": "PMIC_INT",
    "8": "PMIC_POF", "9": "PMIC_GPIO2", "10": "NC", "11": "NC", "12": "3V0", "13": "I2C_SDA",
    "14": "I2C_SCL", "15": "SHPHLD", "16": "PMIC_VSET2", "17": "GND", "18": "PMIC_NTC", "19": "VBAT",
    "20": "VSYS", "21": "VBUS", "22": "VBUSOUT", "23": "CC1", "24": "CC2", "25": "PMIC_LED0",
    "26": "PMIC_LED1", "27": "NC", "28": "GND", "29": "GND", "30": "GND", "31": "GND", "32": "3V0",
    "33": "GND",
}
pwr.place("IC1", f"{LIB}:nPM1300-QEAA", "NPM1300-QEAA-R7", (86.36, 81.28), IC1_NETS,
          fields=fields("Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", "NPM1300-QEAA-R7",
                        "Nordic Semiconductor"))
# BUCK1 (3V0_SD, off at boot: VSET1 = GND) / BUCK2 (3V0, VSET2 = 150k)
L_F = fields("Inductor_SMD:L_Murata_DFE201610P", "DFE201610E-2R2M=P2", "Murata",
             desc="2.2uH 20% 2016 power inductor, Isat 1.8A")
pwr.text("BUCK1 -> 3V0_SD (VSET1=GND: off at boot)", (27.94, 27.94))
two_pin(pwr, "L1", "L", "2.2uH", (30.48, 40.64), "3V0_SD", "SW1", horizontal=False, f=L_F)
two_pin(pwr, "C3", "C", "10uF", (43.18, 40.64), "GND", "3V0_SD")
pwr.text("BUCK2 -> 3V0 (VSET2=150k: 3.0V)", (27.94, 116.84))
two_pin(pwr, "L2", "L", "2.2uH", (30.48, 132.08), "3V0", "SW2", horizontal=False, f=L_F)
two_pin(pwr, "C7", "C", "10uF", (43.18, 132.08), "3V0", "GND")
two_pin(pwr, "C11", "C", "100nF", (55.88, 132.08), "GND", "3V0")
two_pin(pwr, "R2", "R", "150k", (68.58, 132.08), "PMIC_VSET2", "GND")
two_pin(pwr, "R3", "R", "0", (91.44, 137.16), "PMIC_GPIO2", "nRESET")
# NTC option pad: 0R = no thermistor (firmware must set BCHGDISABLESET.DISABLENTC=1),
# or fit a 10k B3380 NTC (ADCNTCRSEL=10K) placed close to the battery
NTC_F = fields(FP_R, R_MPN["0"], "Yageo", desc="0R jumper (default) or 10k NTC thermistor, see Alt_MPN")
NTC_F["Alt_MPN"] = "NCP18XH103F03RB (Murata 10k 1% B25/50=3380K NTC)"
two_pin(pwr, "R20", "R", "0", (124.46, 106.68), "PMIC_NTC", "GND", f=NTC_F)
pwr.text("R20: 0R = NTC off (set DISABLENTC)\nor 10k NTC (ADCNTCRSEL=10K)", (106.68, 119.38))

pwr.text("VSYS / VBAT / VBUS decoupling", (134.62, 27.94))
two_pin(pwr, "C4", "C", "10uF", (134.62, 40.64), "VSYS", "GND")
two_pin(pwr, "C5", "C", "10uF", (144.78, 40.64), "VSYS", "GND")
two_pin(pwr, "C6", "C", "10uF", (154.94, 40.64), "VSYS", "GND")
two_pin(pwr, "C8", "C", "2.2uF", (134.62, 63.5), "VBAT", "GND")
two_pin(pwr, "C9", "C", "1uF", (144.78, 63.5), "VBUS", "GND")
two_pin(pwr, "C10", "C", "1uF", (154.94, 63.5), "VBUSOUT", "GND")

pwr.text("Charge (green) / error (red) LEDs", (134.62, 86.36))
led(pwr, "D2", "GREEN", (139.7, 101.6), "PMIC_LED1", "VSYS")
led(pwr, "D3", "RED", (157.48, 101.6), "PMIC_LED0", "VSYS")

pwr.text("Ship-mode hold", (134.62, 124.46))
pwr.place("SW4", "Switch:SW_Push", "SHPHLD", (152.4, 134.62), {"1": "SHPHLD", "2": "GND"},
          ref_at=(152.4, 130.2), val_at=(152.4, 137.7),
          fields=fields("Button_Switch_SMD:SW_SPST_PTS810", "PTS810 SJM 250 SMTR LFS", "C&K",
                        desc="Tactile switch SPST-NO 4.2x3.2mm"))

pwr.block("USB Connector", 182.88, 20.32, 284.48, 96.52)
pwr.place("J2", "Connector:USB_C_Receptacle_USB2.0_16P", "USB4105-GF-A", (208.28, 55.88),
          {"A1": "GND", "A12": "GND", "B1": "GND", "B12": "GND", "S1": "GND",
           "A4": "VBUS", "A9": "VBUS", "B4": "VBUS", "B9": "VBUS", "A5": "CC1", "B5": "CC2",
           "A6": "USB_DP", "B6": "USB_DP", "A7": "USB_DN", "B7": "USB_DN", "A8": "NC", "B8": "NC"},
          fields=fields("Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
                        "USB4105-GF-A", "GCT", desc="USB 2.0 Type-C receptacle, 16P"))
pwr.pwr_flag("VBUS", (250.19, 30.48), d=(1, 0))
pwr.pwr_flag("GND", (250.19, 88.9), d=(1, 0))
pwr.text("CC1/CC2 go straight to nPM1300 (no external Rd)", (226.06, 93.98), justify="left bottom")

pwr.block("ESD Protection", 182.88, 106.68, 238.76, 160.02)
# PRTR5V0U2X (original) is out of stock until ~Nov 2027 -> ST USBLC6-2SC6, flow-through D+/D-
pwr.place("D1", "Power_Protection:USBLC6-2SC6", "USBLC6-2SC6", (210.82, 133.35),
          {"2": "GND", "1": "USB_DP", "6": "USB_DP", "3": "USB_DN", "4": "USB_DN", "5": "VBUS"},
          fields=fields("Package_TO_SOT_SMD:SOT-23-6", "USBLC6-2SC6", "STMicroelectronics",
                        desc="USB ESD protection, 2 lines + VBUS, SOT-23-6"))

pwr.block("LiPo Battery", 22.86, 152.4, 119.38, 190.5)
pwr.place("J1", "Connector_Generic_MountingPin:Conn_01x02_MountingPin", "LiPo JST-PH", (43.18, 170.18),
          {"1": "BATT_SW", "2": "GND", "MP": "NC"},
          fields=fields(f"{LIB}:JST_PH_S2B-PH-SM4-TB_1x02-1MP_P2.00mm_Horizontal",
                        "S2B-PH-SM4-TB(LF)(SN)", "JST", desc="JST-PH 2-pin SMD right angle"))
pwr.place("SW5", "Switch:SW_SPDT", "OFF | ON", (73.66, 170.18), {"2": "BATT_SW", "1": "VBAT", "3": "NC"},
          ref_at=(73.66, 164.6), val_at=(73.66, 175.8),
          fields=fields(f"{LIB}:SW_SPDT_CK_JS102011SAQN", "JS102011SAQN", "C&K",
                        desc="SPDT slide switch SMD right-angle, 300mA 6VDC (replaces obsolete PCM12SMTR)"))
two_pin(pwr, "C2", "C", "4.7uF", (99.06, 172.72), "VBAT", "GND")
pwr.pwr_flag("VBAT", (109.22, 160.02), d=(1, 0))

pwr.block("Power LED", 127, 152.4, 175.26, 190.5)
two_pin(pwr, "R1", "R", "150", (139.7, 170.18), "VDD", "PWR_LED_A", horizontal=False)
led(pwr, "D8", "GREEN", (157.48, 170.18), "GND", "PWR_LED_A", value="POWER LED")

# ==========================================================================
# Sheet: Debugging_Circuit
# ==========================================================================
dbg = k.Sheet(P, "U_Debugging_Circuit", "Debugging_Circuit.kicad_sch", "Debugging - LEDs, buttons, test points", 4)
dbg.block("LEDS", 22.86, 20.32, 137.16, 93.98)
for i, (ref, col, rref, rval, net) in enumerate([
        ("D4", "RED", "R4", "590", "LED1"), ("D5", "YELLOW", "R5", "750", "LED2"),
        ("D6", "ORANGE", "R6", "1k", "LED3"), ("D7", "GREEN", "R7", "680", "LED4")]):
    x = 38.1 + i * 27.94
    two_pin(dbg, rref, "R", rval, (x, 45.72), net, f"{ref}_A", horizontal=False)
    led(dbg, ref, col, (x, 71.12), "GND", f"{ref}_A")

SW_F = fields("Button_Switch_SMD:SW_SPST_PTS810", "PTS810 SJM 250 SMTR LFS", "C&K",
              desc="Tactile switch SPST-NO 4.2x3.2mm")
dbg.block("Switches", 22.86, 106.68, 137.16, 142.24)
dbg.place("SW1", "Switch:SW_Push", "BTN1", (50.8, 124.46), {"1": "BTN1", "2": "GND"}, fields=SW_F,
          ref_at=(50.8, 120.1), val_at=(50.8, 127.6))
dbg.place("SW2", "Switch:SW_Push", "BTN2", (101.6, 124.46), {"1": "BTN2", "2": "GND"}, fields=SW_F,
          ref_at=(101.6, 120.1), val_at=(101.6, 127.6))
dbg.block("RESET SWITCH", 22.86, 152.4, 137.16, 182.88)
dbg.place("SW3", "Switch:SW_Push", "RESET", (76.2, 167.64), {"1": "nRESET", "2": "GND"}, fields=SW_F,
          ref_at=(76.2, 163.3), val_at=(76.2, 170.8))
dbg.text("BTN1/BTN2/nRESET use MCU internal pull-ups", (27.94, 180.34))

dbg.block("Mechanical", 152.4, 160.02, 182.88, 190.5)
for i, ref in enumerate(("H1", "H2", "H3")):
    dbg.place(ref, "Mechanical:MountingHole", "M2", (160.02, 167.64 + i * 7.62), {},
              fields={"Footprint": "MountingHole:MountingHole_2.2mm_M2", "MPN": "", "Manufacturer": "",
                      "Description": "M2 mounting hole, unplated"},
              ref_at=(166.37, 166.37 + i * 7.62), val_at=(166.37, 168.91 + i * 7.62), in_bom=False)

dbg.block("Test Points", 152.4, 20.32, 279.4, 152.4)
TPS = [("TP1", "VBAT"), ("TP2", "GND"), ("TP3", "I2S_SDIN"), ("TP4", "VSYS"), ("TP5", "PDM_CLK"),
       ("TP6", "I2C_SDA"), ("TP7", "3V0"), ("TP8", "PDM_DIN"), ("TP9", "I2C_SCL"), ("TP10", "3V0_SD"),
       ("TP11", "VDD"), ("TP12", "I2S_BCLK"), ("TP13", "UART_TX"), ("TP14", "UART_RX"), ("TP15", "I2S_LRCK")]
for i, (ref, net) in enumerate(TPS):
    r, c = divmod(i, 3)
    x, y = 165.1 + c * 40.64, 38.1 + r * 22.86
    dbg.place(ref, "Connector:TestPoint", net, (x, y), {"1": net}, rot=90,
              fields={"Footprint": f"{LIB}:TestPoint_Pad_D1.0mm", "MPN": "", "Manufacturer": "",
                      "Description": "SMD test pad 1.0mm"},
              ref_at=(x - 3.0, y - 3.4), val_at=(x - 3.0, y + 3.4), in_bom=False)

# ==========================================================================
# Sheet: IMU
# ==========================================================================
imu = k.Sheet(P, "U_IMU", "IMU.kicad_sch", "IMU - BMI270", 5)
imu.block("BMI270 IMU", 50.8, 38.1, 241.3, 160.02)
imu.place("IC2", f"{LIB}:BMI270", "BMI270", (132.08, 99.06),
          {"1": "GND", "2": "3V0", "3": "3V0", "4": "IMU_INT1", "5": "3V0", "6": "GND", "7": "GND",
           "8": "3V0", "9": "IMU_INT2", "10": "NC", "11": "NC", "12": "3V0", "13": "I2C_SCL", "14": "I2C_SDA"},
          fields=fields("Package_LGA:Bosch_LGA-14_3x2.5mm_P0.5mm", "BMI270", "Bosch Sensortec"))
two_pin(imu, "C15", "C", "100nF", (195.58, 99.06), "GND", "3V0")
two_pin(imu, "C16", "C", "100nF", (208.28, 99.06), "GND", "3V0")
imu.text("C15: VDD (pin 8)   C16: VDDIO (pin 5)", (187.96, 116.84))
imu.text("I2C mode (CSB=VDDIO), address 0x68 (SDO=GND)", (55.88, 154.94))

# ==========================================================================
# Sheet: Sensing_Circuit
# ==========================================================================
sen = k.Sheet(P, "U_Sensing_Circuit", "Sensing_Circuit.kicad_sch", "Sensing - MEMS mics, ADAU7002, microSD", 6)
MIC_F = fields(f"{LIB}:CUI_CMM-4030DT-26154-TR", "CMM-4030DT-26154-TR", "Same Sky (CUI Devices)")

sen.block("PDM MICS", 17.78, 17.78, 142.24, 81.28)
for i, (ref, lr, cref) in enumerate([("MK1", "3V0", "C18"), ("MK2", "GND", "C19")]):
    x = 43.18 + i * 60.96
    sen.place(ref, f"{LIB}:CMM-4030DT-26154", "CMM-4030DT-26154-TR", (x, 50.8),
              {"1": "3V0", "2": lr, "3": "PDM_CLK", "4": "PDM_DIN", "5": "GND", "6": "GND", "7": "GND", "8": "GND"},
              fields=MIC_F)
    two_pin(sen, cref, "C", "100nF", (x - 15.24, 30.48), "GND", "3V0")
sen.text("MK1 L/R=VDD (right ch), MK2 L/R=GND (left ch)", (22.86, 78.74))

sen.block("I2S MICS", 17.78, 93.98, 142.24, 157.48)
for i, (ref, lr, cref) in enumerate([("MK4", "3V0", "C20"), ("MK3", "GND", "C21")]):
    x = 43.18 + i * 60.96
    sen.place(ref, f"{LIB}:CMM-4030DT-26154", "CMM-4030DT-26154-TR", (x, 127),
              {"1": "3V0", "2": lr, "3": "AMB_PDM_CLK", "4": "AMB_PDM_DAT", "5": "GND", "6": "GND", "7": "GND",
               "8": "GND"}, fields=MIC_F)
    two_pin(sen, cref, "C", "100nF", (x - 15.24, 106.68), "GND", "3V0")

sen.block("PDM TO I2S SAMPLER", 152.4, 17.78, 279.4, 81.28)
sen.place("IC3", f"{LIB}:ADAU7002", "ADAU7002ACBZ-R7", (200.66, 50.8),
          {"D2": "3V0", "D1": "3V0", "C2": "I2S_LRCK", "C1": "GND", "B2": "I2S_BCLK", "B1": "I2S_SDIN",
           "A2": "ADAU_PDM_CLK", "A1": "AMB_PDM_DAT"},
          fields=fields(f"{LIB}:ADAU7002_WLCSP-8_1.56x0.76mm_P0.4mm", "ADAU7002ACBZ-R7", "Analog Devices"))
two_pin(sen, "R14", "R", "33", (167.64, 66.04), "ADAU_PDM_CLK", "AMB_PDM_CLK")
two_pin(sen, "C17", "C", "100nF", (248.92, 38.1), "GND", "3V0")
two_pin(sen, "R13", "R", "100k", (264.16, 63.5), "GND", "I2S_SDIN")
sen.text("CONFIG=IOVDD: I2S mode", (157.48, 78.74))

sen.block("SD CARD READER", 152.4, 93.98, 284.48, 162.56)
sen.place("J3", f"{LIB}:DM3AT-SF-PEJM5", "DM3AT-SF-PEJM5(40)", (182.88, 137.16),
          {"1": "SD_DAT2", "2": "SD_CS", "3": "SD_MOSI", "4": "3V0_SD", "5": "SD_SCK", "6": "GND",
           "7": "SD_MISO", "8": "SD_DAT1", "9": "SD_CD", "10": "GND", "11": "GND"},
          fields=fields("Connector_Card:microSD_HC_Hirose_DM3AT-SF-PEJM5", "DM3AT-SF-PEJM5(40)", "Hirose"))
for i, (ref, net) in enumerate([("R17", "SD_DAT2"), ("R18", "SD_CS"), ("R19", "SD_MOSI"),
                                ("R15", "SD_MISO"), ("R16", "SD_DAT1")]):
    two_pin(sen, ref, "R", "47k", (215.9 + i * 10.16, 111.76), "3V0_SD", net)
two_pin(sen, "C22", "C", "10uF", (266.7, 111.76), "GND", "3V0_SD")
two_pin(sen, "C23", "C", "100nF", (266.7, 137.16), "GND", "3V0_SD")
sen.text("SD_CD: MCU internal pull-up", (213.36, 157.48))

# ==========================================================================
# Root sheet + project files
# ==========================================================================
root = k.Sheet(P, "root", f"{NAME}.kicad_sch", "FYP v1 - nRF5340 (BT40F) audio / IMU logger", 1)
P.sheets.remove(root)
sheet_syms = []
for i, sh in enumerate(P.sheets):
    x = 25.4 + (i % 3) * 88.9
    y = 45.72 + (i // 3) * 63.5
    sheet_syms.append(k.sheet_symbol(P, sh, (x, y), (63.5, 38.1)))
root.text("All inter-sheet connections use global labels and power symbols (no sheet pins).", (25.4, 175.26))


def write_footprints():
    pretty = os.path.join(PROJ, f"{LIB}.pretty")
    os.makedirs(pretty, exist_ok=True)
    src = os.path.join(HERE, "XCVR_BT40F.kicad_mod")
    if os.path.exists(src):
        # converted Fanstel footprint; drop its silk pin-1 dot, which sits outside the module
        # outline and would land on the board edge in the corner placement
        with open(src, encoding="utf-8") as f:
            root = k.parse_sexpr(f.read())[0]
        root = [c for c in root if not (isinstance(c, list) and c and c[0] == "fp_circle"
                                        and str(k.find(c, "layer")[1]) == "F.SilkS")]
        with open(os.path.join(pretty, "XCVR_BT40F.kicad_mod"), "w", encoding="utf-8", newline="\n") as f:
            f.write(k.dump_sexpr(root) + "\n")
    import footprints
    import models
    footprints.write_all(pretty)
    shapes = os.path.join(PROJ, f"{LIB}.3dshapes")
    models.write_all(shapes)
    for f in os.listdir(os.path.join(HERE, "models_src")):
        shutil.copy(os.path.join(HERE, "models_src", f), os.path.join(shapes, f))


def main():
    for sh in P.sheets:
        sh.write(PROJ)
    root.write(PROJ, root=True, extra=sheet_syms)
    k.write_symbol_lib(os.path.join(PROJ, f"{LIB}_custom.kicad_sym"),
                       [P.custom_symbols[n] for n in P.custom_symbols])
    with open(os.path.join(PROJ, "sym-lib-table"), "w", newline="\n") as f:
        f.write('(sym_lib_table\n  (version 7)\n'
                f'  (lib (name "{LIB}")(type "KiCad")(uri "${{KIPRJMOD}}/{LIB}_custom.kicad_sym")'
                '(options "")(descr "FYP_v1 custom symbols"))\n)\n')
    with open(os.path.join(PROJ, "fp-lib-table"), "w", newline="\n") as f:
        f.write('(fp_lib_table\n  (version 7)\n'
                f'  (lib (name "{LIB}")(type "KiCad")(uri "${{KIPRJMOD}}/{LIB}.pretty")'
                '(options "")(descr "FYP_v1 custom footprints"))\n)\n')
    pro = os.path.join(PROJ, f"{NAME}.kicad_pro")
    if not os.path.exists(pro):
        with open(pro, "w", newline="\n") as f:
            json.dump({"meta": {"filename": f"{NAME}.kicad_pro", "version": 3},
                       "sheets": [[ROOT_UUID, "Root"]] + [[s.uuid, s.name] for s in P.sheets]}, f, indent=2)
    write_footprints()
    with open(os.path.join(HERE, "expected_pins.json"), "w") as f:
        json.dump({f"{r}.{p}": n for (r, p), n in sorted(P.expected.items())}, f, indent=1)
    print(f"wrote {len(P.sheets) + 1} sheets, {len(P.expected)} pins")


if __name__ == "__main__":
    main()
