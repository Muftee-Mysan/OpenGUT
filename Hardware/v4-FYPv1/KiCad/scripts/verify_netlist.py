"""Check the exported KiCad netlist against
 (a) the pin->net assignments the generator was asked to make, and
 (b) the spec's section 8 net list (schematic_spec_for_kicad.md),
     translated for the agreed fixes (SW4/SW5 refs, P1->D8, 2-pin tactiles,
     PMIC_POF, single shield pin on J3, split USB-C pins).

usage: python scripts/verify_netlist.py out/FYP_v1.net
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kicadgen as k  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = os.path.join(os.path.dirname(HERE), "schematic_spec_for_kicad.md")


def load_netlist(path):
    with open(path, encoding="utf-8") as f:
        root = k.parse_sexpr(f.read())[0]
    pin_net = {}
    for net in k.find_all(k.find(root, "nets"), "net"):
        name = str(k.find(net, "name")[1])
        for node in k.find_all(net, "node"):
            pin_net[(str(k.find(node, "ref")[1]), str(k.find(node, "pin")[1]))] = name
    return pin_net


def short(name):
    return name.rsplit("/", 1)[-1]


# Parts in the spec that were deliberately removed from the design (approved deviations).
# 2026-11-30: debug buttons SW1/SW2 (BTN1/BTN2) removed; only SW3 (RESET) kept.
# 2026-11-30: GPIO LEDs D4-D6/R4-R6 (LED1-LED3) removed; only D7/R7 on LED4 kept.
# 2026-12-01: power LED P1/D8 + R1 removed (constant ~7 mA drain).
REMOVED_REFS = {"SW1", "SW2", "D4", "D5", "D6", "R4", "R5", "R6", "P1", "D8", "R1"}
REMOVED_NETS = {"BTN1", "BTN2", "LED1", "LED2", "LED3"}

# ---- spec section 8 parsing ------------------------------------------------
RENAME_LOCAL = {  # spec "(unnamed)" nodes -> local label names used in the schematic
    ("U1", "F6"): "U1_VBUS", ("U1", "A5"): "MCU_PDM_CLK", ("IC3", "A2"): "ADAU_PDM_CLK",
    ("J3", "1"): "SD_DAT2", ("J3", "8"): "SD_DAT1", ("IC1", "9"): "PMIC_GPIO2",
    ("IC1", "16"): "PMIC_VSET2", ("IC1", "25"): "PMIC_LED0", ("IC1", "26"): "PMIC_LED1",
    ("J1", "1"): "BATT_SW", ("R1", "2"): "PWR_LED_A",
}


def translate(ref, pin):
    """Map spec ref/pin to the schematic's ref/pin(s)."""
    if ref == "P1":
        ref = "D8"
    if ref.startswith("MK"):       # 2026-12-01: CMM-4030DT -> LinkMEMS LMD4030T261-OAS03 pin numbering
        return [(ref, {"1": "3", "2": "4", "3": "1", "4": "2", "5": "6", "6": "5", "7": "8", "8": "7"}[pin])]
    if ref in ("SW1", "SW2"):      # 4-pin (3=signal, 4=GND) -> 2-pin SW_Push
        return [(ref, {"3": "1", "4": "2"}[pin])] if pin in ("3", "4") else []
    if ref in ("SW3", "SW4"):
        return [(ref, pin)] if pin in ("1", "2") else []
    if ref == "IC1" and pin == "18":  # NTC now reaches GND through option pad R20 (0R / 10k NTC)
        return [("R20", "2")]
    if ref == "D1":                # PRTR5V0U2X (SOT-143) -> USBLC6-2SC6 (SOT-23-6)
        return [(ref, q) for q in {"1": ["2"], "2": ["1", "6"], "3": ["3", "4"], "4": ["5"]}[pin]]
    if ref == "J2" and "_" in pin:
        return [(ref, p) for p in pin.split("_")]
    if ref == "J2" and pin.startswith("SH"):
        return [("J2", "S1")]
    if ref == "J3" and pin in ("11", "12", "13", "14"):
        return [("J3", "11")]
    return [(ref, pin)]


def expand(token, last_ref):
    """Expand a spec node token like 'U1.H0–H3', '.5', 'C18–C21 pin 1', 'MK1–4 pins 5–8'."""
    t = re.sub(r"\s*\(.*?\)\s*$", "", token.strip()).replace("–", "-")
    if not t:
        return [], last_ref
    m = re.match(r"^([A-Z]+)(\d+)-(?:[A-Z]+)?(\d+) pins? (\d+)(?:-(\d+))?$", t)
    if m:
        pre, a, b, p1, p2 = m.groups()
        pins = range(int(p1), int(p2 or p1) + 1)
        return [(f"{pre}{i}", str(p)) for i in range(int(a), int(b) + 1) for p in pins], last_ref
    m = re.match(r"^([A-Z]+)(\d+)-(?:[A-Z]+)?(\d+)$", t)            # D4-D7 style (bare refs)
    if m and "." not in t and last_ref is None:
        pre, a, b = m.groups()
        return [(f"{pre}{i}", None) for i in range(int(a), int(b) + 1)], last_ref
    m = re.match(r"^(?:([A-Z]+\d+))?\.?([A-Z]*)(\d+)-\.?([A-Z]*)(\d+)$", t)  # U1.H0-H3 / J3.11-.14 / SH1-SH4
    if m and (m.group(1) or last_ref):
        ref = m.group(1) or last_ref
        pre, a, pre2, b = m.group(2), m.group(3), m.group(4), m.group(5)
        return [(ref, f"{pre}{i}") for i in range(int(a), int(b) + 1)], ref
    m = re.match(r"^([A-Z]+\d+)\.(\w+)$", t)
    if m:
        return [(m.group(1), m.group(2))], m.group(1)
    m = re.match(r"^\.(\w+)$", t)
    if m and last_ref:
        return [(last_ref, m.group(1))], last_ref
    m = re.match(r"^([A-Z]+\d+)(?:\.(\w+))?-([A-Z]+\d+)\.(\w+)$", t)  # R4-D4.2 / R6.2-D6.2: own unnamed net
    if m:
        return [("PAIR", m.groups())], last_ref
    if last_ref and "_" in t:                                        # J2.A1_B12, B1_A12
        return [(last_ref, t)], last_ref
    m = re.match(r"^([A-Z]+\d+)$", t)
    if m:
        return [(m.group(1), None)], m.group(1)
    raise ValueError(f"cannot parse spec token {token!r}")


def spec_nets():
    with open(SPEC, encoding="utf-8") as f:
        text = f.read()
    sec = text.split("## 8. Complete net list", 1)[1].split("\n## 9.", 1)[0]
    out = {}
    for line in sec.splitlines():
        if not line.startswith("| ") or line.startswith("| Net ") or line.startswith("|---"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        net, conns = cells[0], cells[1]
        if net.startswith("(unnamed") or net.startswith("U1_VBUS"):
            net = None
        net = {"PMIC_POF": "PMIC_POF"}.get(net, net)
        nodes = []
        for group in conns.split(";"):
            last = None
            for tok in group.split(","):
                n, last = expand(tok, last)
                nodes += n
        out.setdefault(net, []).append(nodes)
    return out


def main(netfile):
    got = load_netlist(netfile)
    with open(os.path.join(HERE, "expected_pins.json")) as f:
        expected = {tuple(key.split(".", 1)): v for key, v in json.load(f).items()}
    bad = 0
    # (a) generator intent
    for (ref, pin), net in expected.items():
        g = got.get((ref, pin))
        if net is None:
            if g is not None and not g.startswith("unconnected-"):
                print(f"NC pin {ref}.{pin} landed on net {g}")
                bad += 1
        elif g is None or short(g) != net:
            print(f"{ref}.{pin}: expected {net}, got {g}")
            bad += 1
    for key in got:
        if key not in expected:
            print(f"netlist pin {key} not in expected set")
            bad += 1
    print(f"[a] generator intent: {len(expected)} pins checked, {bad} problems")

    # (b) spec section 8
    bad_b = 0
    checked = 0
    for net, rows in spec_nets().items():
        if net in REMOVED_NETS:
            continue
        for nodes in rows:
            ref_pins = []
            pairs = [n for n in nodes if n[0] == "PAIR"
                     and not {n[1][0], n[1][2]} & REMOVED_REFS]
            for _, (ref1, pin1, ref2, pin2) in pairs:
                checked += 1
                n2 = short(got.get((ref2, pin2), "?"))
                ok = n2 != "?" and any(r == ref1 and (pin1 is None or p == pin1) and short(n) == n2
                                       for (r, p), n in got.items())
                if not ok:
                    print(f"[b] pair {ref1}.{pin1}-{ref2}.{pin2}: not on one net ({n2})")
                    bad_b += 1
            nodes = [n for n in nodes if n[0] != "PAIR"]
            if not nodes:
                continue
            nodes = [n for n in nodes if n[0] not in REMOVED_REFS]
            if not nodes:              # every node on this net belonged to a removed part
                continue
            for ref, pin in nodes:
                if pin is None:
                    # bare ref (e.g. "R4" or "D4-D7"): accept if any pin of that ref is on the net
                    ref_pins.append((ref, None))
                    continue
                ref_pins += translate(ref, pin)
            if net is None:
                # unnamed nets: every listed pin must share one net
                names = set()
                for ref, pin in ref_pins:
                    if pin is None:
                        continue
                    names.add(short(got.get((ref, pin), "?")))
                    checked += 1
                if len(names) != 1 or "?" in names:
                    print(f"[b] unnamed group {ref_pins}: nets {names}")
                    bad_b += 1
                continue
            for ref, pin in ref_pins:
                if pin is None:
                    on = [p for (r, p), n in got.items() if r == ref and short(n) == net]
                    checked += 1
                    if not on:
                        print(f"[b] {ref}: no pin on {net}")
                        bad_b += 1
                    continue
                checked += 1
                g = short(got.get((ref, pin), "?"))
                if g != net:
                    print(f"[b] {net}: {ref}.{pin} is on {g}")
                    bad_b += 1
    print(f"[b] spec section 8: {checked} pin references checked, {bad_b} problems")
    return bad + bad_b


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1]) else 0)
