"""Build FYP_v1.kicad_pcb from the exported netlist: outline, 4-layer JLCPCB stackup,
rules/netclasses, component placement and plane pours.

Run with KiCad's Python:
  "C:/Program Files/KiCad/9.0/bin/python.exe" scripts/build_pcb.py
Needs out/FYP_v1.net (scripts/check.sh exports it). Overwrites FYP_v1.kicad_pcb.
"""
import json
import os
import shutil
import sys
import tempfile

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import kicadgen as k  # noqa: E402

PROJ = os.path.dirname(HERE)
NET = os.path.join(PROJ, "out", "FYP_v1.net")
PCB = os.path.join(PROJ, "FYP_v1.kicad_pcb")
PRO = os.path.join(PROJ, "FYP_v1.kicad_pro")
STOCK_FP = os.path.join(k.KICAD_SHARE, "footprints")

# ---------------------------------------------------------------------------
# Board geometry (mm, board-local; origin = top-left corner of the outline)
# ---------------------------------------------------------------------------
ORG = (100.0, 100.0)          # where board-local (0,0) sits on the KiCad page
W, H = 44.0, 44.0             # square (2026-12-01: grown from 40 mm for routing room)
CORNER_R = 1.5
HOLES = {"H1": (40.5, 19.7), "H2": (3.5, 40.5), "H3": (40.5, 40.5)}

# BT40F in the top-left corner, antenna along the top edge. The footprint carries Fanstel's
# all-layer keep-out over the antenna half; we add >= 5 mm of copper-free margin on its inner side.
U1_AT = (8.0, 11.0)
ANTENNA_KEEPOUT = (0.0, 0.0, 20.6, 10.4)        # x0, y0, x1, y1 (all copper layers)
VDD_REGION = (16.6, 10.6, 21.0, 16.2)           # In2 VDD island under the module caps column (2026-12-01: shrunk from x=0.3 so slow nets can use In2 under the module)

TOP, BOT = "F", "B"
# ref: (x, y, rotation_deg, side). Bottom-side parts are given in TOP-VIEW coordinates.
PLACE = {
    # 2026-12-01: board grown 40 -> 44 mm. The extra 4 mm goes (a) in x between the module/cap
    # column and the SD socket + PMIC corner (routing corridor for the module -> PMIC nets) and
    # (b) in y below the module / SD band. Centre-line features are centred on x = 22.
    # --- MCU (top, fixed in the top-left corner) -------------------------------
    "U1": (U1_AT[0], U1_AT[1], 0, TOP),
    "C12": (18.8, 11.4, 0, TOP), "C13": (18.8, 13.0, 0, TOP), "C14": (18.8, 14.6, 0, TOP),
    "R8": (18.8, 16.2, 0, TOP), "C1": (18.8, 17.8, 0, TOP), "R9": (18.8, 19.4, 0, TOP),
    "JS1": (W - 3.7, 28.6, 90, TOP),         # SWD header on the right edge
    # --- SD socket (top), card slot on the right edge ------------------------
    "J3": (W - 8.65, 9.4, 90, TOP),
    # --- connectors on the edges (top) ----------------------------------------
    "SW5": (1.8, 29.0, 270, TOP),            # JS102011SAQN: body flush with the left edge, actuator overhangs
    "J1": (11.0, H - 5.0, 0, TOP),           # battery JST, cable from the bottom edge
    "J2": (W / 2, H - 3.675, 0, TOP),        # USB-C centred on the bottom edge
    "D1": (W / 2 + 7.8, H - 6.5, 0, TOP),    # USBLC6-2SC6 next to the USB connector
    # --- user interface (top) -------------------------------------------------
    # one symmetric row about x = 22: RESET | MK4 | MK3 | SHPHLD (RESET by the MCU, SHPHLD by the PMIC)
    "SW3": (12.5, 26.8, 0, TOP), "SW4": (31.5, 26.8, 0, TOP),         # RESET / SHPHLD
    # --- ambient (AMB, I2S) mics on top, near the centre ----------------------
    "MK4": (19.0, 26.8, 0, TOP), "MK3": (25.0, 26.8, 0, TOP),
    "C20": (19.0, 23.6, 0, TOP), "C21": (25.0, 23.6, 0, TOP),         # decoupling right above each mic
    # --- body (PDM) mics on the bottom, centred; caps beside them -------------
    "MK1": (20.2, 22.0, 0, BOT), "MK2": (23.8, 22.0, 0, BOT),   # side by side, centred on the board
    # everything else on the bottom keeps >= MIC_CLEAR from the body-mic bodies (cone seat)
    "C18": (12.85, 22.0, 90, BOT), "C19": (31.15, 22.0, 90, BOT),      # mirrored about the mic pair
    "R12": (31.15, 25.4, 90, BOT),           # PDM clock series resistor
    # --- IMU (bottom) ---------------------------------------------------------
    "IC2": (7.5, 27.6, 0, BOT), "C15": (7.5, 25.2, 0, BOT), "C16": (7.5, 30.0, 0, BOT),
    "R10": (7.5, 32.4, 0, BOT), "R11": (7.5, 34.0, 0, BOT),
    "C2": (9.0, 38.0, 0, BOT),               # VBAT cap near the switch / battery connector
    # --- ADAU7002 below the mic zone, between the USB-C shell legs (bottom) ----
    "IC3": (23.0, 33.6, 0, BOT), "C17": (20.5, 33.6, 90, BOT),
    "R13": (25.5, 33.6, 90, BOT), "R14": (23.0, 36.3, 0, BOT),
    # --- SD pull-ups + supply caps, bottom-right ------------------------------
    "R15": (34.4, 32.6, 90, BOT), "R16": (36.0, 32.6, 90, BOT), "R17": (37.6, 32.6, 90, BOT),
    "R18": (39.2, 32.6, 90, BOT), "R19": (40.8, 32.6, 90, BOT),         # SD pull-ups: one row, 1.6 mm pitch
    "C22": (34.4, 35.9, 90, BOT), "C23": (36.0, 35.9, 90, BOT),         # SD supply caps under it
    # --- PMIC VBAT/VBUS/VBUSOUT caps: stack at the right edge by IC1 pins 19-22 -
    "C8": (W - 2.0, 6.0, 0, BOT), "C9": (W - 2.0, 7.6, 0, BOT), "C10": (W - 2.0, 9.2, 0, BOT),
}
# blink LED (P1.10) + resistor on top, centred between the ambient mics and USB/JST.
# 2026-11-30/12-01: debug LEDs D4-D6/R4-R6, buttons SW1/SW2 and power LED D8/R1 removed.
LED_ROW = ["D7", "R7"]
for i, ref in enumerate(LED_ROW):
    PLACE[ref] = (W / 2 - 0.775 + i * 1.55, 30.8, 90, TOP)
PLACE["D2"] = (W - 4.5, 35.7, 0, TOP)    # PMIC charge (green) / error (red) LEDs, by the USB port
PLACE["D3"] = (W - 4.5, 37.3, 0, TOP)

# PMIC cluster: designed and hand-routed top-side around IC1 at (24.0, 25.5); placed MIRRORED
# (about the horizontal axis) on the bottom side at PMIC_AT, under the SD socket.
# (x, y) here are the top-side design coordinates.
PMIC_DESIGN_ORIGIN = (24.0, 25.5)
PMIC_AT = (36.6, 7.0)
PMIC_PARTS = {
    "IC1": (24.0, 25.5, 0),
    "L1": (20.35, 21.3, 180), "C3": (21.075, 18.75, 270),
    "L2": (19.8, 28.4, 90), "C7": (22.0, 30.4, 0),
    "C5": (18.0, 23.2, 180), "C4": (18.0, 24.75, 180), "C6": (18.0, 26.3, 180),
    "C11": (24.6, 30.4, 90), "R3": (26.2, 30.4, 90), "R2": (27.7, 30.4, 90),
    "R20": (29.3, 30.4, 270),                # NTC option pad (0R / 10k NTC)
}


def pmic_xy(x, y):
    """Top-side design coords -> board coords of the mirrored bottom-side cluster."""
    return (round(PMIC_AT[0] + (x - PMIC_DESIGN_ORIGIN[0]), 4), round(PMIC_AT[1] - (y - PMIC_DESIGN_ORIGIN[1]), 4))


for ref, (x, y, rot) in PMIC_PARTS.items():
    PLACE[ref] = (*pmic_xy(x, y), (-rot) % 360, BOT)

# Hand-routed power loops: (net, width, layer, [points]) in board coordinates
PMIC_SW1, PMIC_SW2 = "/U_Power_Management/SW1", "/U_Power_Management/SW2"
_PMIC_ROUTES = [   # top-side design coordinates, mirrored below
    (PMIC_SW1, 0.3, [(21.562, 24.75), (19.625, 24.75), (19.625, 21.3)]),        # SW1 -> L1
    ("3V0_SD", 0.4, [(21.562, 23.75), (21.075, 23.75), (21.075, 21.3)]),       # VOUT1 -> L1
    ("3V0_SD", 0.4, [(21.075, 21.3), (21.075, 19.525)]),                       # L1 -> C3
    (PMIC_SW2, 0.3, [(21.562, 25.75), (19.8, 25.75), (19.8, 27.675)]),          # SW2 -> L2
    ("VSYS", 0.25, [(21.562, 25.25), (18.775, 25.25)]),                         # PVDD -> C4
    ("VSYS", 0.4, [(18.775, 23.2), (18.775, 26.3)]),                            # C4/C5/C6
    ("GND", 0.4, [(17.225, 23.2), (17.225, 26.3)]),                             # their GND side
    ("GND", 0.25, [(21.562, 24.25), (22.4, 24.25)]),                            # PVSS1 -> EP
    ("GND", 0.25, [(21.562, 26.25), (22.4, 26.25)]),                            # PVSS2 -> EP
    *[("GND", 0.25, [(x, 23.062), (x, 23.9)]) for x in (22.75, 23.25, 23.75, 24.25)],  # LS pins 28-31
    ("3V0", 0.3, [(22.25, 23.062), (22.25, 21.6)]),                             # VOUT2 -> via
    ("3V0", 0.4, [(19.8, 29.125), (21.225, 30.4)]),                             # L2 -> C7
]
ROUTES = [(net, w, "B.Cu", [pmic_xy(*p) for p in pts]) for net, w, pts in _PMIC_ROUTES]
ROUTE_VIAS = [("3V0", pmic_xy(22.25, 21.6))]

# test pads on the bottom side under the module (no assembly needed), 4 x 4 grid; labelled
# with their number above each pad (silk_cleanup) because "TPnn" does not fit at this pitch
TP_GRID = (1.4, 11.8, 2.5, 2.2)          # x0, y0, column pitch, row pitch
for i in range(15):
    r, c = divmod(i, 4)
    PLACE[f"TP{i + 1}"] = (TP_GRID[0] + c * TP_GRID[2], TP_GRID[1] + r * TP_GRID[3], 0, BOT)
for ref, (x, y) in HOLES.items():
    PLACE[ref] = (x, y, 0, TOP)

# keep-clear zone for the conical acoustic structure around the body mics (bottom side):
# no other component courtyard may come within MIC_CLEAR of either mic body (3.0 x 4.0 mm)
BODY_MICS = ("MK1", "MK2")
MIC_BODY = (3.0, 4.0)
MIC_CLEAR = 5.0

SILK_TEXT = [("OpenGut", (17.4, 5.2), 90, 1.6, "F.SilkS"),
             ("FYP v1", (19.4, 5.2), 90, 1.0, "F.SilkS"),
             # button functions under each button, battery polarity beside the JST pads (J1.1 = +, J1.2 = GND)
             ("RESET", (12.5, 29.55), 0, 0.8, "F.SilkS"),
             ("SHIP/WAKE", (31.5, 29.55), 0, 0.8, "F.SilkS"),
             ("+", (8.0, 34.6), 0, 1.2, "F.SilkS"),
             ("-", (14.0, 34.6), 0, 1.2, "F.SilkS")]

# ---------------------------------------------------------------------------
# Netclasses (JLCPCB 4-layer: 0.09 mm min track/space; we use 0.15 by default)
# ---------------------------------------------------------------------------
NETCLASSES = [
    dict(name="Default", clearance=0.15, track_width=0.15, via_diameter=0.4, via_drill=0.2),
    dict(name="Power", clearance=0.15, track_width=0.3, via_diameter=0.5, via_drill=0.25),
    dict(name="Switch", clearance=0.2, track_width=0.3, via_diameter=0.5, via_drill=0.25),
    dict(name="USB", clearance=0.15, track_width=0.2, via_diameter=0.45, via_drill=0.25,
         diff_pair_width=0.2, diff_pair_gap=0.15),
]
NETCLASS_PATTERNS = [
    ("Power", "GND"), ("Power", "3V0"), ("Power", "3V0_SD"), ("Power", "VDD"), ("Power", "VBAT"),
    ("Power", "VSYS"), ("Power", "VBUS"), ("Power", "VBUSOUT"), ("Power", "/U_MCU/U1_VBUS"),
    ("Power", "/U_Power_Management/BATT_SW"),
    ("Switch", "/U_Power_Management/SW1"), ("Switch", "/U_Power_Management/SW2"),
    ("USB", "USB_DP"), ("USB", "USB_DN"),
]

STACKUP = """\t\t(stackup
\t\t\t(layer "F.SilkS" (type "Top Silk Screen"))
\t\t\t(layer "F.Paste" (type "Top Solder Paste"))
\t\t\t(layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))
\t\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.2104) (material "7628") (epsilon_r 4.4) (loss_tangent 0.02))
\t\t\t(layer "In1.Cu" (type "copper") (thickness 0.0152))
\t\t\t(layer "dielectric 2" (type "core") (thickness 1.065) (material "FR4") (epsilon_r 4.6) (loss_tangent 0.02))
\t\t\t(layer "In2.Cu" (type "copper") (thickness 0.0152))
\t\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.2104) (material "7628") (epsilon_r 4.4) (loss_tangent 0.02))
\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))
\t\t\t(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
\t\t\t(layer "B.Paste" (type "Bottom Solder Paste"))
\t\t\t(layer "B.SilkS" (type "Bottom Silk Screen"))
\t\t\t(copper_finish "ENIG")
\t\t\t(dielectric_constraints no)
\t\t)
"""


def log(*a):
    if os.environ.get('PCB_DEBUG'):
        print(*a, flush=True)


def mm(v):
    return pcbnew.FromMM(v)


def pt(x, y):
    return pcbnew.VECTOR2I(mm(ORG[0] + x), mm(ORG[1] + y))


# ---------------------------------------------------------------------------
# Netlist
# ---------------------------------------------------------------------------
def _pad_map(fp):
    out = {}
    for p in fp.Pads():
        q = p.GetPosition()
        out.setdefault(p.GetNumber(), []).append((pcbnew.ToMM(q.x) - ORG[0], pcbnew.ToMM(q.y) - ORG[1]))
    return {k: sorted(v) for k, v in out.items()}


def mirror_orient(fp, fpid, ref):
    """Pick the orientation of a flipped PMIC part so its pads sit exactly on the mirrored
    positions of the top-side design (KiCad's flip convention is not assumed)."""
    dx, dy, drot = PMIC_PARTS[ref]
    ref_fp = load_fp(fpid)
    ref_fp.SetPosition(pt(dx, dy))
    ref_fp.SetOrientationDegrees(drot)
    want = {k: sorted(pmic_xy(*q) for q in v) for k, v in _pad_map(ref_fp).items()}
    best = None
    for cand in (0, 90, 180, 270):
        fp.SetOrientationDegrees(cand)
        got = _pad_map(fp)
        err = max(abs(a[0] - b[0]) + abs(a[1] - b[1]) for k in want for a, b in zip(want[k], got[k]))
        if best is None or err < best[0]:
            best = (err, cand)
    fp.SetOrientationDegrees(best[1])
    if best[0] > 0.01:
        raise SystemExit(f"{ref}: no orientation reproduces the mirrored pad layout (err {best[0]:.3f} mm)")


def read_netlist():
    with open(NET, encoding="utf-8") as f:
        root = k.parse_sexpr(f.read())[0]
    comps = {}
    for c in k.find_all(k.find(root, "components"), "comp"):
        ref = str(k.find(c, "ref")[1])
        fields = {str(fl[1][1]): (str(fl[2]) if len(fl) > 2 else "")
                  for fl in k.find_all(k.find(c, "fields") or [], "field")}
        sp = k.find(c, "sheetpath")
        comps[ref] = dict(
            value=str(k.find(c, "value")[1]), footprint=str(k.find(c, "footprint")[1]),
            fields=fields, sheet_tstamps=str(k.find(sp, "tstamps")[1]), sheet_names=str(k.find(sp, "names")[1]),
            tstamp=str(k.find(c, "tstamps")[1]))
    nets = {}
    for n in k.find_all(k.find(root, "nets"), "net"):
        nets[str(k.find(n, "name")[1])] = [(str(k.find(nd, "ref")[1]), str(k.find(nd, "pin")[1]))
                                           for nd in k.find_all(n, "node")]
    return comps, nets


# ---------------------------------------------------------------------------
# Footprint loading (copy single .kicad_mod files into a tiny temp library;
# loading straight from the big stock libraries is very slow)
# ---------------------------------------------------------------------------
_tmp = tempfile.mkdtemp(prefix="fyp_fp_")
_tmp_lib = os.path.join(_tmp, "cache.pretty")
os.makedirs(_tmp_lib)


def load_fp(fpid):
    lib, name = fpid.split(":", 1)
    src_dir = os.path.join(PROJ, "FYP_v1.pretty") if lib == "FYP_v1" else os.path.join(STOCK_FP, lib + ".pretty")
    dst = os.path.join(_tmp_lib, name + ".kicad_mod")
    if not os.path.exists(dst):
        shutil.copy(os.path.join(src_dir, name + ".kicad_mod"), dst)
    fp = pcbnew.FootprintLoad(_tmp_lib, name)
    if fp is None:
        raise RuntimeError(f"cannot load {fpid}")
    fp.SetFPID(pcbnew.LIB_ID(lib, name))
    return fp


PROJECT_MODELS = {"USB_C_Receptacle_HRO_TYPE-C-31-M-12": "USB_C_Receptacle_HRO_TYPE-C-31-M-12.step"}


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------
def edge_line(board, a, b):
    s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(pt(*a))
    s.SetEnd(pt(*b))
    s.SetLayer(pcbnew.Edge_Cuts)
    s.SetWidth(mm(0.05))
    board.Add(s)


def edge_arc(board, centre, start, end):
    s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_ARC)
    s.SetCenter(pt(*centre))
    s.SetStart(pt(*start))
    s.SetEnd(pt(*end))
    s.SetLayer(pcbnew.Edge_Cuts)
    s.SetWidth(mm(0.05))
    board.Add(s)


def outline(board):
    r = CORNER_R
    edge_line(board, (r, 0), (W - r, 0))
    edge_line(board, (W, r), (W, H - r))
    edge_line(board, (W - r, H), (r, H))
    edge_line(board, (0, H - r), (0, r))
    # arcs are drawn clockwise on screen from start to end around the centre
    edge_arc(board, (W - r, r), (W - r, 0), (W, r))
    edge_arc(board, (W - r, H - r), (W, H - r), (W - r, H))
    edge_arc(board, (r, H - r), (r, H), (0, H - r))
    edge_arc(board, (r, r), (0, r), (r, 0))


def rect_poly(x0, y0, x1, y1):
    chain = pcbnew.SHAPE_LINE_CHAIN()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        chain.Append(pt(x, y))
    chain.SetClosed(True)
    return chain


def add_zone(board, layer, netname, poly_pts, priority=0, name=""):
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    z.SetNet(board.FindNet(netname))
    chain = pcbnew.SHAPE_LINE_CHAIN()
    for x, y in poly_pts:
        chain.Append(pt(x, y))
    chain.SetClosed(True)
    z.Outline().AddOutline(chain)
    z.SetAssignedPriority(priority)
    z.SetLocalClearance(mm(0.2))
    z.SetMinThickness(mm(0.2))
    z.SetThermalReliefGap(mm(0.25))
    z.SetThermalReliefSpokeWidth(mm(0.3))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THT_THERMAL)
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    if name:
        z.SetZoneName(name)
    board.Add(z)
    return z


# ---------------------------------------------------------------------------
def build():
    comps, nets = read_netlist()
    missing = sorted(set(comps) - set(PLACE))
    extra = sorted(set(PLACE) - set(comps))
    if missing or extra:
        raise SystemExit(f"placement table mismatch: missing {missing}, unknown {extra}")

    log('board')
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(4)
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(mm(1.6))

    netinfo = {}
    for name in nets:
        ni = pcbnew.NETINFO_ITEM(board, name)
        board.Add(ni)
        netinfo[name] = ni
    pin_net = {node: name for name, nodes in nets.items() for node in nodes}

    log('nets done')
    for ref, c in sorted(comps.items()):
        log('fp', ref)
        fp = load_fp(c["footprint"])
        fp.SetReference(ref)
        fp.SetValue(c["value"])
        for key in ("MPN", "Manufacturer", "LCSC"):
            if c["fields"].get(key):
                fp.SetField(key, c["fields"][key])
                fld = fp.GetFieldByName(key)
                if fld:
                    fld.SetVisible(False)
        fp.SetPath(pcbnew.KIID_PATH(c["sheet_tstamps"] + c["tstamp"]))
        fp.SetSheetname(c["sheet_names"].strip("/").split("/")[-1] or "Root")
        fp.SetSheetfile(c["sheet_names"])
        board.Add(fp)
        x, y, rot, side = PLACE[ref]
        fp.SetPosition(pt(x, y))
        if side == BOT:
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        fp.SetOrientationDegrees(rot)
        if ref in PMIC_PARTS:
            mirror_orient(fp, c["footprint"], ref)
        for pad in fp.Pads():
            name = pin_net.get((ref, pad.GetNumber()))
            if name:
                pad.SetNet(netinfo[name])
        # smaller reference text keeps the dense layout legible
        r = fp.Reference()
        r.SetTextSize(pcbnew.VECTOR2I(mm(0.6), mm(0.6)))
        r.SetTextThickness(mm(0.1))

    log('outline')
    for net, width, layer, pts in ROUTES:
        lid = pcbnew.B_Cu if layer == "B.Cu" else pcbnew.F_Cu
        for a, b in zip(pts, pts[1:]):
            _add_track(board, pt(*a), pt(*b), netinfo[net], lid, width)
    for net, (x, y) in ROUTE_VIAS:
        v = pt(x, y)
        _add_via(board, v.x, v.y, netinfo[net], pcbnew.F_Cu)
    outline(board)
    mic_zone(board)

    # planes: In1 = solid GND, In2 = 3V0 with VSYS / VDD islands, outer layers GND fill
    inset = 0.3
    full = [(inset, inset), (W - inset, inset), (W - inset, H - inset), (inset, H - inset)]
    add_zone(board, pcbnew.In1_Cu, "GND", full, 0, "GND_plane")
    add_zone(board, pcbnew.In2_Cu, "3V0", full, 0, "3V0_plane")
    # VDD (module supply, fed from 3V0 through R8) gets its own In2 region under/next to the module
    vx0, vy0, vx1, vy1 = VDD_REGION
    add_zone(board, pcbnew.In2_Cu, "VDD", [(vx0, vy0), (vx1, vy0), (vx1, vy1), (vx0, vy1)], 1, "VDD_island")
    antenna_keepout(board)
    for text, (x, y), ang, size, layer in SILK_TEXT:
        t = pcbnew.PCB_TEXT(board)
        t.SetText(text)
        t.SetPosition(pt(x, y))
        t.SetLayer(pcbnew.F_SilkS if layer.startswith("F") else pcbnew.B_SilkS)
        t.SetTextSize(pcbnew.VECTOR2I(mm(size), mm(size)))
        t.SetTextThickness(mm(max(0.15, size * 0.15)))   # JLCPCB minimum stroke 0.15 mm
        t.SetTextAngleDegrees(ang)
        board.Add(t)
    add_zone(board, pcbnew.F_Cu, "GND", full, 0, "GND_top")
    add_zone(board, pcbnew.B_Cu, "GND", full, 0, "GND_bottom")

    log('save')
    pcbnew.SaveBoard(PCB, board)
    patch_stackup()
    fill_zones()
    patch_project()      # last: LoadBoard/SaveBoard rewrites the .kicad_pro
    print(f"placed {len(comps)} footprints, {len(nets)} nets -> {PCB}")


# ---------------------------------------------------------------------------
# Plane fan-out: a via + short track from every SMD pad on a plane net
# ---------------------------------------------------------------------------
PLANE_NETS = {"GND", "3V0", "VDD"}
VIA_D, VIA_DRILL, FAN_W = 0.5, 0.25, 0.3
CLR = 0.2                                  # via/track to other-net copper
NO_VIA_FPS = {"IC2", "IC3", "MK1", "MK2", "MK3", "MK4", "U1", "J1", "J2", "SW1", "SW2", "SW3", "SW4", "SW5", "JS1", "H1", "H2", "H3"}


def _bb(item, grow=0.0):
    b = item.GetBoundingBox()
    g = mm(grow)
    return (b.GetLeft() - g, b.GetTop() - g, b.GetRight() + g, b.GetBottom() + g)


def _seg_rect_dist(a, b, r):
    """Distance (internal units) from segment a-b to axis-aligned rect r (0 if touching)."""
    import math
    x0, y0, x1, y1 = r

    def pd(px, py):
        dx = max(x0 - px, 0, px - x1)
        dy = max(y0 - py, 0, py - y1)
        return math.hypot(dx, dy)
    n = 12
    return min(pd(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1))


def fanout(board):
    import math
    pads = [p for fp in board.GetFootprints() for p in fp.Pads()]
    obstacles = [(p.GetNetname(), _bb(p), p) for p in pads]
    obstacles += [(t.GetNetname(), _bb(t), t) for t in board.GetTracks()]   # hand routes + their vias
    avoid = []
    for fp in board.GetFootprints():
        if fp.GetReference() in NO_VIA_FPS:
            avoid.append(_bb(fp, 0.1) if fp.GetReference() != "U1" else
                         (mm(ORG[0] + 0.3), mm(ORG[1]), mm(ORG[0] + 16.6), mm(ORG[1] + 21.8)))
    ax0, ay0, ax1, ay1 = ANTENNA_KEEPOUT
    avoid.append((mm(ORG[0] + ax0), mm(ORG[1] + ay0), mm(ORG[0] + ax1), mm(ORG[1] + ay1)))
    vias = [(t.GetPosition().x, t.GetPosition().y, t.GetNetname()) for t in board.GetTracks()
            if t.GetClass() == "PCB_VIA"]
    edge = (mm(ORG[0] + 0.6), mm(ORG[1] + 0.6), mm(ORG[0] + W - 0.6), mm(ORG[1] + H - 0.6))
    vdd_r = tuple(mm(o + v) for o, v in zip((ORG[0], ORG[1], ORG[0], ORG[1]), VDD_REGION))
    rv = mm(VIA_D / 2)
    # rule-area keep-outs (board + footprint-embedded, e.g. under the SD socket) that forbid vias
    no_via = [z for z in board.Zones() if z.GetIsRuleArea() and z.GetDoNotAllowVias()]
    for fp in board.GetFootprints():
        no_via += [z for z in fp.Zones() if z.GetIsRuleArea() and z.GetDoNotAllowVias()]

    def in_rect(x, y, r, g=0):
        return r[0] - g <= x <= r[2] + g and r[1] - g <= y <= r[3] + g

    def via_ok(x, y, net):
        if not in_rect(x, y, edge):
            return False
        if any(z.Outline().Collide(pcbnew.VECTOR2I(int(x), int(y)), int(rv + mm(0.1))) for z in no_via):
            return False
        if any(in_rect(x, y, a, rv) for a in avoid):
            return False
        # 3V0 vias must land on the 3V0 part of In2, VDD vias on the VDD island
        if net == "3V0" and in_rect(x, y, vdd_r, mm(0.5)):
            return False
        if net == "VDD" and not in_rect(x, y, vdd_r, -mm(0.6)):
            return False
        for n, r, _ in obstacles:
            if n != net and _seg_rect_dist((x, y), (x, y), r) < rv + mm(CLR):
                return False
        for vx, vy, vn in vias:
            if math.hypot(vx - x, vy - y) < 2 * rv + mm(CLR if vn != net else 0.15):
                return False
        return True

    def track_ok(a, b, net, own, width):
        for n, r, p in obstacles:
            if n != net and p is not own and _seg_rect_dist(a, b, r) < mm(width / 2 + CLR):
                return False
        return True

    added = 0
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if ref in NO_VIA_FPS or ref == "J3" or ref.startswith("TP"):
            continue
        c = fp.GetPosition()
        cu = pcbnew.B_Cu if fp.IsFlipped() else pcbnew.F_Cu
        for pad in fp.Pads():
            net = pad.GetNetname()
            if net not in PLANE_NETS or pad.GetAttribute() != pcbnew.PAD_ATTRIB_SMD:
                continue
            if connected_pad(board, pad):      # already has a same-net track/via (e.g. after routing)
                continue
            pc = pad.GetPosition()
            if ref == "IC1" and pad.GetNumber() != "33":          # QFN pins are hand-routed
                continue
            if ref == "IC1":                                      # exposed pad: 3x3 thermal vias
                for i in (-1, 0, 1):
                    for j in (-1, 0, 1):
                        _add_via(board, pc.x + mm(1.0 * i), pc.y + mm(1.0 * j), pad.GetNet(), pad.GetLayer())
                        vias.append((pc.x + mm(1.0 * i), pc.y + mm(1.0 * j), net))
                        added += 1
                continue
            b = _bb(pad)
            half = max(b[2] - b[0], b[3] - b[1]) / 2
            ox, oy = pc.x - c.x, pc.y - c.y
            base = math.atan2(oy, ox) if (ox or oy) else 0.0
            done = False
            for dist in (0.55, 0.75, 1.0, 1.3):
                for k in (0, 1, -1, 2, -2, 3, -3, 4):
                    ang = base + k * math.pi / 4
                    x = int(pc.x + math.cos(ang) * (half + mm(dist)))
                    y = int(pc.y + math.sin(ang) * (half + mm(dist)))
                    if via_ok(x, y, net) and track_ok((pc.x, pc.y), (x, y), net, pad,
                                                      min(FAN_W, pcbnew.ToMM(min(b[2] - b[0], b[3] - b[1])))):
                        _add_via(board, x, y, pad.GetNet(), cu)
                        _add_track(board, pc, pcbnew.VECTOR2I(x, y), pad.GetNet(), cu,
                                   min(FAN_W, pcbnew.ToMM(min(b[2] - b[0], b[3] - b[1]))))
                        vias.append((x, y, net))
                        added += 1
                        done = True
                        break
                if done:
                    break
    log(f"fan-out vias: {added}")
    return added


def connected_pad(board, pad):
    """True if a same-net track end or via lies on this pad."""
    bb = pad.GetBoundingBox()
    for t in board.GetTracks():
        if t.GetNetCode() != pad.GetNetCode():
            continue
        pts = [t.GetPosition()] if t.GetClass() == "PCB_VIA" else [t.GetStart(), t.GetEnd()]
        if any(bb.Contains(q) for q in pts):
            return True
    return False


def _add_via(board, x, y, net, layer):
    v = pcbnew.PCB_VIA(board)
    v.SetPosition(pcbnew.VECTOR2I(int(x), int(y)))
    v.SetWidth(mm(VIA_D))
    v.SetDrill(mm(VIA_DRILL))
    v.SetNet(net)
    board.Add(v)


def _add_track(board, a, b, net, layer, width=FAN_W):
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(a)
    t.SetEnd(b)
    t.SetWidth(mm(width))
    t.SetLayer(layer)
    t.SetNet(net)
    board.Add(t)


def _rect_dist(a, b):
    """Gap between two axis-aligned rects (x0, y0, x1, y1) in mm (0 if overlapping)."""
    import math
    dx = max(b[0] - a[2], a[0] - b[2], 0)
    dy = max(b[1] - a[3], a[1] - b[3], 0)
    return math.hypot(dx, dy)


def mic_zone(board):
    """Draw the body-mic keep-clear outline on B.Fab and fail the build if a bottom-side
    component courtyard intrudes on it."""
    import math
    bodies = []
    for ref in BODY_MICS:
        x, y = PLACE[ref][:2]
        bodies.append((x - MIC_BODY[0] / 2, y - MIC_BODY[1] / 2, x + MIC_BODY[0] / 2, y + MIC_BODY[1] / 2))
    for x0, y0, x1, y1 in bodies:                    # rounded-rect outline = body grown by MIC_CLEAR
        pts = []
        for cx, cy, a0 in ((x1, y0, -90), (x1, y1, 0), (x0, y1, 90), (x0, y0, 180)):
            for k in range(7):
                a = math.radians(a0 + k * 15)
                pts.append((cx + MIC_CLEAR * math.cos(a), cy + MIC_CLEAR * math.sin(a)))
        for a, b in zip(pts, pts[1:] + pts[:1]):
            sh = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
            sh.SetStart(pt(*a))
            sh.SetEnd(pt(*b))
            sh.SetLayer(pcbnew.B_Fab)
            sh.SetWidth(mm(0.1))
            board.Add(sh)
    t = pcbnew.PCB_TEXT(board)
    t.SetText("MIC CONE KEEP-CLEAR")
    t.SetPosition(pt((bodies[0][0] + bodies[1][2]) / 2, bodies[0][1] - MIC_CLEAR + 1.0))
    t.SetLayer(pcbnew.B_Fab)
    t.SetMirrored(True)
    t.SetTextSize(pcbnew.VECTOR2I(mm(0.8), mm(0.8)))
    board.Add(t)
    bad = []
    for fp in board.GetFootprints():
        if not fp.IsFlipped() or fp.GetReference() in BODY_MICS:
            continue
        fp.BuildCourtyardCaches()
        cy = fp.GetCourtyard(pcbnew.B_CrtYd)
        bb = cy.BBox() if cy.OutlineCount() else fp.GetBoundingBox(False)
        r = (pcbnew.ToMM(bb.GetLeft()) - ORG[0], pcbnew.ToMM(bb.GetTop()) - ORG[1],
             pcbnew.ToMM(bb.GetRight()) - ORG[0], pcbnew.ToMM(bb.GetBottom()) - ORG[1])
        gap = min(_rect_dist(r, b) for b in bodies)
        if gap < MIC_CLEAR - 1e-3:
            bad.append(f"{fp.GetReference()} ({gap:.2f} mm)")
    if bad:
        raise SystemExit("bottom parts inside the mic keep-clear zone: " + ", ".join(bad))
    log("mic keep-clear zone OK")


# ---------------------------------------------------------------------------
# Silkscreen clean-up: place every reference designator where it hits nothing
# ---------------------------------------------------------------------------
SILK_SIZES = ((0.8, 0.15), (0.7, 0.15))   # (height, stroke); JLCPCB needs >= ~0.15 mm strokes
SILK_FIXED = {"U1": (21.0, 5.2, 90), "JS1": (40.3, 23.3, 0), "D1": (29.8, 40.0, 0)}       # hand-picked spots (board mm, angle): module label in the antenna margin
SILK_KINDS = ("top", "bottom", "right_h", "left_h", "right_v", "left_v", "top_v", "bottom_v")
# per-part preferred label kinds (tried first, in this order)
SILK_PREFS = {**{r: ("bottom_v", "top_v") for r in LED_ROW},
              **{r: ("right_h",) for r in ("C12", "C13", "C14", "R8", "C1", "R9")}}
SILK_GAP = 0.12


def _bbox_mm(b, grow=0.0):
    return (pcbnew.ToMM(b.GetLeft()) - grow, pcbnew.ToMM(b.GetTop()) - grow,
            pcbnew.ToMM(b.GetRight()) + grow, pcbnew.ToMM(b.GetBottom()) + grow)


def _text_rect(t, grow=0.0):
    """Tight box around a text's actual strokes (KiCad's field bbox includes line spacing)."""
    return _bbox_mm(t.GetEffectiveTextShape().BBox(), grow)


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _courtyard_mm(fp):
    fp.BuildCourtyardCaches()
    cy = fp.GetCourtyard(pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd)
    return _bbox_mm(cy.BBox() if cy.OutlineCount() else fp.GetBoundingBox(False))


def _silk_text(board, text, x_iu, y_iu, layer, size, stroke):
    t = pcbnew.PCB_TEXT(board)
    t.SetText(text)
    t.SetLayer(layer)
    t.SetMirrored(layer == pcbnew.B_SilkS)
    t.SetTextSize(pcbnew.VECTOR2I(mm(size), mm(size)))
    t.SetTextThickness(mm(stroke))
    t.SetPosition(pcbnew.VECTOR2I(int(x_iu), int(y_iu)))
    board.Add(t)
    return t


def silk_cleanup(board):
    fps = list(board.GetFootprints())
    edge_in = (ORG[0] + 0.25, ORG[1] + 0.25, ORG[0] + W - 0.25, ORG[1] + H - 0.25)
    for fp in fps:
        ref = fp.GetReference()
        if ref.startswith("H"):
            fp.Reference().SetVisible(False)
        for g in list(fp.GraphicalItems()):
            if g.GetLayer() not in (pcbnew.F_SilkS, pcbnew.B_SilkS) or g.GetClass() == "PCB_TEXT":
                continue
            r = _bbox_mm(g.GetBoundingBox())
            off_edge = r[0] < edge_in[0] or r[1] < edge_in[1] or r[2] > edge_in[2] or r[3] > edge_in[3]
            if ref.startswith("TP") or off_edge:
                fp.Remove(g)
    side = {fp.GetReference(): ("B" if fp.IsFlipped() else "F") for fp in fps}
    pads = {"F": [], "B": []}
    court = {"F": [], "B": []}
    lines = {"F": [], "B": []}           # footprints' silk graphics, as (owner, rect)
    texts = {"F": [], "B": []}
    for fp in fps:
        s = side[fp.GetReference()]
        for p in fp.Pads():
            r = _bbox_mm(p.GetBoundingBox(), SILK_GAP)
            if p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH):
                pads["F"].append(r)
                pads["B"].append(r)
            else:
                pads[s].append(r)
        court[s].append((fp.GetReference(), _courtyard_mm(fp)))
        for g in fp.GraphicalItems():
            if g.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS) and g.GetClass() != "PCB_TEXT":
                gs = "B" if g.GetLayer() == pcbnew.B_SilkS else "F"
                lines[gs].append((fp.GetReference(), _bbox_mm(g.GetBoundingBox(), 0.08)))
    for d in board.GetDrawings():
        if d.GetClass() == "PCB_TEXT" and d.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
            texts["B" if d.GetLayer() == pcbnew.B_SilkS else "F"].append(_text_rect(d, SILK_GAP))
    inside = (ORG[0] + 0.4, ORG[1] + 0.4, ORG[0] + W - 0.4, ORG[1] + H - 0.4)

    def free(rect, s, ref):
        if not (rect[0] >= inside[0] and rect[1] >= inside[1] and rect[2] <= inside[2] and rect[3] <= inside[3]):
            return False
        if any(_overlap(rect, p) for p in pads[s]):
            return False
        if any(_overlap(rect, (c[0] + 0.3, c[1] + 0.3, c[2] - 0.3, c[3] - 0.3)) for r, c in court[s] if r != ref):
            return False
        if any(_overlap(rect, l) for r, l in lines[s] if r != ref):
            return False
        return not any(_overlap(rect, t) for t in texts[s])

    # test points: their number above each pad instead of the (too long) reference
    for fp in fps:
        ref = fp.GetReference()
        if ref.startswith("TP"):
            fp.Reference().SetVisible(False)
            q = fp.GetPosition()
            t = _silk_text(board, ref[2:], q.x, q.y - mm(1.0), pcbnew.B_SilkS, 0.7, 0.12)
            texts["B"].append(_text_rect(t, SILK_GAP))
    hdr = pt(TP_GRID[0] + 1.5 * TP_GRID[2], TP_GRID[1] - 2.1)
    t = _silk_text(board, "TP", hdr.x, hdr.y, pcbnew.B_SilkS, 0.8, 0.15)
    texts["B"].append(_text_rect(t, SILK_GAP))

    # biggest parts first: connectors, switches, ICs and mics get the best spots
    order = sorted((fp for fp in fps if not fp.GetReference().startswith(("TP", "H"))),
                   key=lambda f: -(lambda c: (c[2] - c[0]) * (c[3] - c[1]))(_courtyard_mm(f)))
    hidden = []

    def candidate(kind, f, g, h, box):
        x0, y0, x1, y1 = box
        xf, yf = x0 + f * (x1 - x0), y0 + f * (y1 - y0)
        return {"top": (xf, y0 - g - h / 2, 0, 0), "bottom": (xf, y1 + g + h / 2, 0, 0),
                "left_v": (x0 - g - h / 2, yf, 90, 0), "right_v": (x1 + g + h / 2, yf, 90, 0),
                "left_h": (x0 - g, yf, 0, -1), "right_h": (x1 + g, yf, 0, 1),
                "top_v": (xf, y0 - g, 90, -2), "bottom_v": (xf, y1 + g, 90, 2)}[kind]

    for fp in order:
        ref, s = fp.GetReference(), side[fp.GetReference()]
        field = fp.Reference()
        field.SetVisible(True)
        box = _courtyard_mm(fp)
        placed = False
        if ref in SILK_FIXED:
            fx, fy, fa = SILK_FIXED[ref]
            field.SetTextSize(pcbnew.VECTOR2I(mm(SILK_SIZES[0][0]), mm(SILK_SIZES[0][0])))
            field.SetTextThickness(mm(SILK_SIZES[0][1]))
            field.SetTextAngleDegrees(fa)
            field.SetPosition(pt(fx, fy))
            texts[s].append(_text_rect(field, SILK_GAP))
            continue
        kinds = list(SILK_PREFS.get(ref, ())) + [k_ for k_ in SILK_KINDS if k_ not in SILK_PREFS.get(ref, ())]
        for h, stroke in SILK_SIZES:
            field.SetTextSize(pcbnew.VECTOR2I(mm(h), mm(h)))
            field.SetTextThickness(mm(stroke))
            for extra in (0.0, 0.4, 0.8, 1.3, 2.0):
                g = 0.15 + extra
                for f in (0.5, 0.25, 0.75, 0.0, 1.0):
                    for kind in kinds:
                        px, py, ang, shift = candidate(kind, f, g, h, box)
                        field.SetTextAngleDegrees(ang)
                        field.SetPosition(pcbnew.VECTOR2I(mm(px), mm(py)))
                        r = _text_rect(field)
                        if shift in (-1, 1):                   # beside the part: move fully clear of it
                            half = (r[2] - r[0]) / 2
                            field.SetPosition(pcbnew.VECTOR2I(mm(px + shift * half), mm(py)))
                            r = _text_rect(field)
                        elif shift in (-2, 2):                 # vertical text above / below the part
                            half = (r[3] - r[1]) / 2
                            field.SetPosition(pcbnew.VECTOR2I(mm(px), mm(py + (shift / 2) * half)))
                            r = _text_rect(field)
                        if free(r, s, ref):
                            texts[s].append((r[0] - SILK_GAP, r[1] - SILK_GAP, r[2] + SILK_GAP, r[3] + SILK_GAP))
                            placed = True
                            break
                    if placed:
                        break
                if placed:
                    break
            if placed:
                break
        if not placed:
            field.SetVisible(False)
            hidden.append(ref)
    log(f"silk: {len(order) - len(hidden)} references placed, hidden (no room): {', '.join(hidden) or 'none'}")


def antenna_keepout(board):
    """All-layer rule area: no copper within the BT40F antenna area + 5 mm inner margin."""
    x0, y0, x1, y1 = ANTENNA_KEEPOUT
    z = pcbnew.ZONE(board)
    z.SetIsRuleArea(True)
    z.SetLayerSet(pcbnew.LSET.AllCuMask())
    z.SetDoNotAllowTracks(True)
    z.SetDoNotAllowVias(True)
    z.SetDoNotAllowPads(True)
    z.SetDoNotAllowCopperPour(True)
    z.SetDoNotAllowFootprints(False)
    z.SetZoneName("ANTENNA_KEEPOUT")
    chain = pcbnew.SHAPE_LINE_CHAIN()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        chain.Append(pt(x, y))
    chain.SetClosed(True)
    z.Outline().AddOutline(chain)
    board.Add(z)


def fill_zones():
    """Zone filling needs a fully initialised board, so reload the saved file first."""
    log('fill')
    board = pcbnew.LoadBoard(PCB)
    fanout(board)
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    silk_cleanup(board)
    pcbnew.SaveBoard(PCB, board)


def patch_stackup():
    with open(PCB, encoding="utf-8") as f:
        text = f.read()
    # KiCad's 3D library has no model for these stock footprints: point them at our simplified
    # models (scripts/models.py). Done on the file text because pcbnew's Models() returns copies.
    for name, model in PROJECT_MODELS.items():
        text = text.replace("${KICAD9_3DMODEL_DIR}/Connector_USB.3dshapes/%s.step" % name,
                            "${KIPRJMOD}/FYP_v1.3dshapes/" + model)
    if "(stackup" not in text:
        text = text.replace("\t(setup\n", "\t(setup\n" + STACKUP, 1)
    with open(PCB, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def patch_project():
    with open(PRO, encoding="utf-8") as f:
        pro = json.load(f)
    ns = pro.setdefault("net_settings", {})
    base = {"bus_width": 12, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25, "diff_pair_width": 0.2,
            "line_style": 0, "microvia_diameter": 0.3, "microvia_drill": 0.1, "pcb_color": "rgba(0, 0, 0, 0.000)",
            "schematic_color": "rgba(0, 0, 0, 0.000)", "wire_width": 6}
    classes = []
    for i, nc in enumerate(NETCLASSES):
        d = dict(base)
        d.update(nc)
        d["priority"] = 2147483647 if nc["name"] == "Default" else i
        classes.append(d)
    ns["classes"] = classes
    ns["netclass_patterns"] = [{"netclass": c, "pattern": p} for c, p in NETCLASS_PATTERNS]
    ns.setdefault("meta", {"version": 4})
    bd = pro.setdefault("board", {}).setdefault("design_settings", {})
    bd["rules"] = {
        "max_error": 0.005, "min_clearance": 0.1, "min_connection": 0.1, "min_copper_edge_clearance": 0.3,
        "min_groove_width": 0.0, "min_hole_clearance": 0.25, "min_hole_to_hole": 0.25,
        "min_microvia_diameter": 0.2, "min_microvia_drill": 0.1, "min_resolved_spokes": 1,
        "min_silk_clearance": 0.0, "min_text_height": 0.5, "min_text_thickness": 0.08,
        "min_through_hole_diameter": 0.15, "min_track_width": 0.1, "min_via_annular_width": 0.1,
        "min_via_diameter": 0.35, "solder_mask_clearance": 0.0, "solder_mask_min_width": 0.0,
        "solder_mask_to_copper_clearance": 0.0, "use_height_for_length_calcs": True,
    }
    bd.setdefault("meta", {"version": 2})
    with open(PRO, "w", encoding="utf-8", newline="\n") as f:
        json.dump(pro, f, indent=2)


if __name__ == "__main__":
    build()
