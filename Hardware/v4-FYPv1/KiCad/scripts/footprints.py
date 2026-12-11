"""Custom footprints for parts with no KiCad stock footprint.

CMM-4030DT-26154-TR: Same Sky datasheet (09/11/2024) p.3 "Recommended PCB Layout, Top View".
ADAU7002 WLCSP-8 (CB-8-6): ADI datasheet Rev. C, Fig. 2 / Fig. 22 (0.4 mm pitch, 0.26 mm balls).
"""
import os
import re

import kicadgen as k
from kicadgen import Q

FP_VERSION = "20241229"
MODEL_DIR = "${KIPRJMOD}/FYP_v1.3dshapes"
STOCK = os.path.join(k.KICAD_SHARE, "footprints")


def _model(fp, file, rotate=(0, 0, 0), offset=(0, 0, 0)):
    fp.insert(len(fp) - 1, ["model", Q(f"{MODEL_DIR}/{file}"), ["offset", ["xyz", *offset]],
                            ["scale", ["xyz", 1, 1, 1]], ["rotate", ["xyz", *rotate]]])


def _fp(name, descr, tags):
    return ["footprint", Q(name), ["version", FP_VERSION], ["generator", Q("fyp_kicadgen")],
            ["generator_version", Q("9.0")], ["layer", Q("F.Cu")], ["descr", Q(descr)], ["tags", Q(tags)],
            ["attr", "smd"]]


def _prop(fp, key, val, at, layer, hide=False):
    e = ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]
    node = ["property", Q(key), Q(val), ["at", at[0], at[1], 0], ["layer", Q(layer)]]
    if hide:
        node.append(["hide", "yes"])
    node += [["uuid", Q(k.uid(fp[1], key))], e]
    fp.append(node)


def _line(fp, a, b, layer, w):
    fp.append(["fp_line", ["start", a[0], a[1]], ["end", b[0], b[1]],
               ["stroke", ["width", w], ["type", "solid"]], ["layer", Q(layer)],
               ["uuid", Q(k.uid(fp[1], "line", a, b, layer))]])


def _rect(fp, a, b, layer, w):
    fp.append(["fp_rect", ["start", a[0], a[1]], ["end", b[0], b[1]],
               ["stroke", ["width", w], ["type", "solid"]], ["fill", "no"], ["layer", Q(layer)],
               ["uuid", Q(k.uid(fp[1], "rect", a, b, layer))]])


def _circle(fp, c, r, layer, w, fill=True):
    fp.append(["fp_circle", ["center", c[0], c[1]], ["end", c[0] + r, c[1]],
               ["stroke", ["width", w], ["type", "solid"]], ["fill", "yes" if fill else "no"],
               ["layer", Q(layer)], ["uuid", Q(k.uid(fp[1], "circ", c, layer))]])


def _pad(fp, num, shape, at, size, rratio=0.25):
    node = ["pad", Q(num), "smd", shape, ["at", at[0], at[1]], ["size", size[0], size[1]],
            ["layers", Q("F.Cu"), Q("F.Mask"), Q("F.Paste")]]
    if shape == "roundrect":
        node.append(["roundrect_rratio", rratio])
    node.append(["uuid", Q(k.uid(fp[1], "pad", num, at))])
    fp.append(node)


def _corners(fp, hw, hh, arm, layer="F.SilkS", w=0.12):
    for sx in (-1, 1):
        for sy in (-1, 1):
            c = (sx * hw, sy * hh)
            _line(fp, c, (c[0] - sx * arm, c[1]), layer, w)
            _line(fp, c, (c[0], c[1] - sy * arm), layer, w)


def cmm4030():
    name = "CUI_CMM-4030DT-26154-TR"
    fp = _fp(name, "Same Sky CMM-4030DT-26154-TR PDM MEMS microphone, top port, 4.0x3.0x1.0mm",
             "microphone MEMS PDM top-port")
    _prop(fp, "Reference", "REF**", (0, -3.2), "F.SilkS")
    _prop(fp, "Value", name, (0, 3.2), "F.Fab")
    # top view: pads 7/5 on the short (3 mm) edges, 8 (left) / 6 (right) long pads, 1-4 centre
    _pad(fp, "7", "roundrect", (0, -1.75), (1.30, 0.40))
    _pad(fp, "5", "roundrect", (0, 1.75), (1.30, 0.40))
    _pad(fp, "8", "roundrect", (-1.25, 0), (0.40, 2.30))
    _pad(fp, "6", "roundrect", (1.25, 0), (0.40, 2.30))
    _pad(fp, "3", "roundrect", (-0.425, -0.675), (0.45, 0.95))
    _pad(fp, "2", "roundrect", (0.425, -0.675), (0.45, 0.95))
    _pad(fp, "4", "roundrect", (-0.425, 0.675), (0.45, 0.95))
    _pad(fp, "1", "roundrect", (0.425, 0.675), (0.45, 0.95))
    _rect(fp, (-1.5, -2.0), (1.5, 2.0), "F.Fab", 0.1)
    _circle(fp, (0, -0.78), 0.125, "F.Fab", 0.05, fill=False)   # acoustic port position (1.22 from top edge)
    _corners(fp, 1.61, 2.11, 0.5)
    _circle(fp, (1.95, 2.3), 0.12, "F.SilkS", 0.12)              # pin 1 (VDD) marker
    _rect(fp, (-1.75, -2.25), (1.75, 2.25), "F.CrtYd", 0.05)
    _prop(fp, "Datasheet", "https://www.sameskydevices.com/product/resource/cmm-4030dt-26154-tr.pdf",
          (0, 0), "F.Fab", hide=True)
    fp.append(["embedded_fonts", "no"])
    _model(fp, "CUI_CMM-4030DT.step", rotate=MIC_ROT, offset=MIC_OFFSET)   # Same Sky model (26354 pkg)
    return name, fp


def adau7002():
    name = "ADAU7002_WLCSP-8_1.56x0.76mm_P0.4mm"
    fp = _fp(name, "ADI WLCSP-8 (CB-8-6), 1.56x0.76mm, 2x4 balls, 0.4mm pitch, NSMD 0.22mm pads",
             "WLCSP CSP ADAU7002")
    _prop(fp, "Reference", "REF**", (0, -1.6), "F.SilkS")
    _prop(fp, "Value", name, (0, 1.6), "F.Fab")
    # top view: column 1 left, column 2 right; rows A (top) .. D (bottom)
    for r, row in enumerate("ABCD"):
        for c, col in enumerate("12"):
            _pad(fp, f"{row}{col}", "circle", (-0.2 + 0.4 * c, -0.6 + 0.4 * r), (0.22, 0.22))
    _rect(fp, (-0.38, -0.78), (0.38, 0.78), "F.Fab", 0.1)
    _corners(fp, 0.5, 0.9, 0.25)
    _circle(fp, (-0.75, -0.95), 0.08, "F.SilkS", 0.12)          # ball A1 marker
    _rect(fp, (-0.65, -1.05), (0.65, 1.05), "F.CrtYd", 0.05)
    _prop(fp, "Datasheet", "https://www.analog.com/media/en/technical-documentation/data-sheets/ADAU7002.pdf",
          (0, 0), "F.Fab", hide=True)
    fp.append(["embedded_fonts", "no"])
    _model(fp, "ADAU7002_WLCSP-8_1.56x0.76mm_P0.4mm.step")                # simplified (models.py)
    return name, fp


MIC_ROT, MIC_OFFSET = (-90, 0, 0), (0, 0, 0)  # KiCad sign is opposite to Altium ROTX=90

# stock footprints whose referenced 3D model does not exist in KiCad's library: copy them into the
# project library pointing at our simplified models
STOCK_COPIES = [
    ("Connector_JST", "JST_PH_S2B-PH-SM4-TB_1x02-1MP_P2.00mm_Horizontal"),
    ("Button_Switch_SMD", "SW_SPDT_CK_JS102011SAQN"),
]
# stock footprints copied without their silkscreen (dense test-pad grid is labelled by number)
SILKLESS_COPIES = [("TestPoint", "TestPoint_Pad_D1.0mm")]


def strip_silk(text):
    """Remove every fp_* graphic on F/B.SilkS from a .kicad_mod text."""
    root = k.parse_sexpr(text)[0]
    keep = [c for c in root if not (isinstance(c, list) and c and str(c[0]).startswith("fp_")
                                    and k.find(c, "layer") and str(k.find(c, "layer")[1]) in ("F.SilkS", "B.SilkS"))]
    return k.dump_sexpr(keep) + "\n"


def stock_copy(folder, lib, name):
    with open(os.path.join(STOCK, lib + ".pretty", name + ".kicad_mod"), encoding="utf-8") as f:
        text = f.read()
    text = re.sub(r'\(model "[^"]*"', f'(model "{MODEL_DIR}/{name}.step"', text, count=1)
    text = re.sub(r'\(descr "', '(descr "[FYP_v1 copy: simplified 3D model] ', text, count=1)
    with open(os.path.join(folder, name + ".kicad_mod"), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_all(folder):
    for lib, name in STOCK_COPIES:
        stock_copy(folder, lib, name)
    for lib, name in SILKLESS_COPIES:
        with open(os.path.join(STOCK, lib + ".pretty", name + ".kicad_mod"), encoding="utf-8") as f:
            text = strip_silk(f.read())
        with open(os.path.join(folder, name + ".kicad_mod"), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    for name, fp in (cmm4030(), adau7002()):
        with open(os.path.join(folder, name + ".kicad_mod"), "w", encoding="utf-8", newline="\n") as f:
            f.write(k.dump_sexpr(fp) + "\n")
