"""2026-12-01: swap MK1-MK4 from Same Sky CMM-4030DT-26154-TR to LinkMEMS LMD4030T261-OAS03 (LCSC C54320680).

Same 4x3x1 mm top-port LGA-8 copper; only pin numbering differs (LinkMEMS: 1 CLK, 2 DATA, 3 VDD, 4 L/R).
Pins are renumbered so symbol, footprint and datasheet agree. Run with KiCad closed:
  python scripts/swap_mic.py              (symbol lib, schematic, footprint, expected_pins.json)
  "C:/Program Files/KiCad/9.0/bin/python.exe" scripts/swap_mic.py --pcb   (board)
"""
import json, os, re, sys

os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAP = {"1": "3", "2": "4", "3": "1", "4": "2", "5": "6", "6": "5", "7": "8", "8": "7"}  # CUI pad -> LinkMEMS pin
OLD_SYM, NEW_SYM = "CMM-4030DT-26154", "LMD4030T261-OAS03"
OLD_FP, NEW_FP = "CUI_CMM-4030DT-26154-TR", "LinkMEMS_LMD4030T261-OAS03"
MPN, MFR, LCSC = "LMD4030T261-OAS03", "LinkMEMS", "C54320680"
DS = "https://www.lcsc.com/product-detail/C54320680.html"
DESC = "LinkMEMS LMD4030T261-OAS03 PDM MEMS microphone, top port, 4.0x3.0x1.0mm, -26dBFS, SNR 65dB"


def remap_numbers(block, key):
    return re.sub(r'\(%s "(\d)"' % key, lambda m: '(%s "%s"' % (key, MAP[m.group(1)]), block)


def sexp_end(s, i):
    d = 0
    for j in range(i, len(s)):
        if s[j] == "(":
            d += 1
        elif s[j] == ")":
            d -= 1
            if d == 0:
                return j + 1


def fix_symbol_def(s, head):
    i = s.index(head)
    j = sexp_end(s, i)
    b = remap_numbers(s[i:j], "number").replace(OLD_SYM, NEW_SYM)
    b = b.replace('"CMM-4030DT-26154-TR"', '"%s"' % MPN).replace("FYP_v1:" + OLD_FP, "FYP_v1:" + NEW_FP)
    b = re.sub(r'(\(property "Datasheet" )"[^"]*"', r'\1"%s"' % DS, b, count=1)
    b = re.sub(r'(\(property "Description" )"[^"]*"', r'\1"%s"' % DESC, b, count=1)
    return s[:i] + b + s[j:]


def schematic():
    # symbol library
    p = "FYP_v1_custom.kicad_sym"
    s = open(p, encoding="utf-8").read()
    if NEW_SYM not in s:
        s = fix_symbol_def(s, '\t(symbol "%s"\n' % OLD_SYM)
        open(p, "w", encoding="utf-8", newline="").write(s)
    # sheet: embedded lib symbol + 4 instances
    p = "Sensing_Circuit.kicad_sch"
    s = open(p, encoding="utf-8").read()
    s = fix_symbol_def(s, '(symbol "FYP_v1:%s"\n' % OLD_SYM)
    n = 0
    for m in list(re.finditer(r'\n\t\(symbol\n\t\t\(lib_id "FYP_v1:%s"\)' % OLD_SYM, s))[::-1]:
        i = m.start() + 1
        j = sexp_end(s, i)
        b = remap_numbers(s[i:j], "pin").replace("FYP_v1:" + OLD_SYM, "FYP_v1:" + NEW_SYM)
        b = b.replace('(property "Value" "CMM-4030DT-26154-TR"', '(property "Value" "%s"' % MPN)
        b = b.replace("FYP_v1:" + OLD_FP, "FYP_v1:" + NEW_FP)
        for k, v in (("MPN", MPN), ("Manufacturer", MFR), ("LCSC", LCSC), ("Datasheet", DS), ("Description", DESC)):
            b = re.sub(r'(\(property "%s" )"[^"]*"' % k, lambda mm: mm.group(1) + '"%s"' % v, b, count=1)
        s = s[:i] + b + s[j:]
        n += 1
    open(p, "w", encoding="utf-8", newline="").write(s)
    print("schematic: %d mic instances updated" % n)
    # footprint
    src = open("FYP_v1.pretty/%s.kicad_mod" % OLD_FP, encoding="utf-8").read()
    fp = remap_numbers(src, "pad").replace(OLD_FP, NEW_FP)
    fp = re.sub(r'\(descr "[^"]*"', '(descr "%s"' % DESC, fp)
    fp = re.sub(r'(\(property "Datasheet" )"[^"]*"', r'\1"%s"' % DS, fp)
    open("FYP_v1.pretty/%s.kicad_mod" % NEW_FP, "w", encoding="utf-8", newline="").write(fp)
    # expected pins for verify_netlist
    p = "scripts/expected_pins.json"
    d = json.load(open(p, encoding="utf-8"))
    out = {}
    for k, v in d.items():
        ref, pin = k.split(".", 1)
        out[f"{ref}.{MAP[pin]}" if ref.startswith("MK") else k] = v
    json.dump(out, open(p, "w", encoding="utf-8"), indent=1)
    print("expected_pins.json remapped")


def pcb():
    import pcbnew
    b = pcbnew.LoadBoard("FYP_v1.kicad_pcb")
    for f in b.GetFootprints():
        if not f.GetReference().startswith("MK"):
            continue
        pads = list(f.Pads())
        olds = [p.GetNumber() for p in pads]
        for p, o in zip(pads, olds):
            p.SetNumber(MAP[o])
        f.SetFPID(pcbnew.LIB_ID("FYP_v1", NEW_FP))
        f.SetValue(MPN)
        for k, v in (("MPN", MPN), ("Manufacturer", MFR), ("LCSC", LCSC), ("Datasheet", DS), ("Description", DESC)):
            f.SetField(k, v)
            f.GetFieldByName(k).SetVisible(False)
        print(f.GetReference(), [(p.GetNumber(), p.GetNetname()) for p in f.Pads()][:4])
    pcbnew.SaveBoard("FYP_v1.kicad_pcb", b)


if __name__ == "__main__":
    pcb() if "--pcb" in sys.argv else schematic()
