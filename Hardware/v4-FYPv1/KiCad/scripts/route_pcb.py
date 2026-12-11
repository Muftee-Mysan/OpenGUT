"""Autoroute FYP_v1.kicad_pcb with Freerouting (Specctra DSN -> SES round trip).

Run with KiCad's Python AFTER build_pcb.py:
  "C:/Program Files/KiCad/9.0/bin/python.exe" scripts/route_pcb.py <freerouting.jar> [passes]

- Existing tracks/vias (hand-routed BUCK loops, plane fan-out) are locked so the router keeps them.
- In1.Cu (GND) and In2.Cu (3V0/VDD) are declared power planes in the DSN: signals route on F.Cu/B.Cu only.
- The routed board is saved over FYP_v1.kicad_pcb (a copy of the unrouted board is kept in out/).
"""
import os
import re
import shutil
import subprocess
import sys

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
PCB = os.path.join(PROJ, "FYP_v1.kicad_pcb")
OUT = os.path.join(PROJ, "out")
DSN = os.path.join(OUT, "FYP_v1.dsn")
SES = os.path.join(OUT, "FYP_v1.ses")
ROUTED_DSN = os.path.join(OUT, "FYP_v1_routed.dsn")   # full routed design incl. plane-net vias
PLANES = {"In1.Cu", "In2.Cu"}


def export_dsn():
    board = pcbnew.LoadBoard(PCB)
    for t in board.GetTracks():
        # RP_UNLOCK=1: only plane-net copper and the hand-routed PMIC loops stay fixed; signal routes
        # already on the board are handed to Freerouting as movable wiring (it may shove/reroute them)
        t.SetLocked(not UNLOCK or _fixed(t.GetNetname()))
    if not pcbnew.ExportSpecctraDSN(board, DSN):
        raise SystemExit("DSN export failed")
    with open(DSN, encoding="utf-8") as f:
        text = f.read()
    # the outer-layer GND pours are re-filled by KiCad after import; in the DSN they would be solid
    # copper blocking the signal layers, so drop them (keep only the inner In1/In2 planes)
    for layer in ("F.Cu", "B.Cu"):
        while True:
            i = text.find("(plane GND (polygon %s " % layer)
            if i < 0:
                break
            depth, j = 0, i
            while True:
                c = text[j]
                depth += (c == "(") - (c == ")")
                j += 1
                if depth == 0:
                    break
            text = text[:i] + text[j:]
    if IN2_SIGNAL:
        text = _in2_signal(text)
        planes = set() if IN1_SIGNAL else {"In1.Cu"}
    else:
        # In2 holds the 3V0 plane with a higher-priority VDD region inside it. KiCad resolves the overlap
        # by priority; Freerouting needs split planes, so notch the 3V0 polygon around the VDD region.
        text = _split_in2(text)
        planes = PLANES
    # inner copper layers carry the GND / 3V0 planes: no signal routing there
    for layer in planes:
        text, n = re.subn(r"\(layer %s\s*\(type signal\)" % re.escape(layer),
                          "(layer %s (type power)" % layer, text)
        if n != 1:
            raise SystemExit(f"could not mark {layer} as a power layer in the DSN")
    with open(DSN, "w", encoding="utf-8") as f:
        f.write(text)
    return board


IN2_SIGNAL = os.environ.get("RP_IN2_SIGNAL") == "1"
# 2026-12-01 (user-approved): slow control / status nets may also use In2 (the 3V0 plane layer);
# In1 stays a solid GND plane. Everything else is limited to F.Cu / B.Cu.
SLOW_NETS = ["nRESET", "I2C_SCL", "I2C_SDA", "PMIC_INT", "PMIC_POF", "IMU_INT1", "IMU_INT2",
             "/U_Power_Management/SHPHLD", "LED4", "/U_Power_Management/PMIC_LED0",
             "/U_Power_Management/PMIC_LED1", "SD_CD", "UART_TX", "UART_RX",
             "/U_Power_Management/PMIC_GPIO2", "/U_Power_Management/PMIC_VSET2", "/U_Debugging_Circuit/D7_A"]
# 2026-12-01 (user): In1 need not be a pure GND plane. RP_IN1_SIGNAL=1 makes it a signal layer for every
# class, with a GND pour that KiCad fills around the tracks (GND joins the ignored plane class).
IN1_SIGNAL = os.environ.get("RP_IN1_SIGNAL") == "1"
IN2_PMIC_KEEPOUT = (28.5, 0.0, 44.0, 15.8)   # board mm: PMIC cluster + margin (44 x 44 board)
IN2_PLANE_NETS = ["3V0", "VDD"]          # reach In2 through vias; the pour fills around the slow tracks


def _in2_signal(text):
    """Make In2 a signal layer for the Slow class only; drop the In2 plane polygons and put 3V0 / VDD
    into an ignored class (they connect through their plane vias, KiCad pours In2 afterwards)."""
    drop = [("VDD", "In2"), ("3V0", "In2")] + ([("GND", "In1")] if IN1_SIGNAL else [])
    for net, lay in drop:
        m = re.search(r"\(plane %s \(polygon %s\.Cu 0\s+[-\d\s]+\)\)" % (net, lay), text)
        if m:
            text = text[:m.start()] + text[m.end():]
    def q(n):
        return '"%s"' % n if re.search(r'[\s()"]', n) else n
    plane_nets = IN2_PLANE_NETS + (["GND"] if IN1_SIGNAL else [])
    outer = "F.Cu In1.Cu B.Cu" if IN1_SIGNAL else "F.Cu B.Cu"
    slow_layers = "F.Cu In1.Cu In2.Cu B.Cu" if IN1_SIGNAL else "F.Cu In2.Cu B.Cu"
    if os.environ.get("RP_NO_IN2") == "1":       # 3 signal layers: In2 stays a pure 3V0 / VDD plane
        slow_layers = outer
    moved = set(SLOW_NETS) | set(plane_nets)
    out, pos = [], 0
    for m in re.finditer(r"\(class (\S+)(.*?)\(circuit", text, re.S):
        names = [n for n in re.findall(r'"[^"]*"|[^\s"]+', m.group(2)) if n.strip('"') not in moved]
        out.append(text[pos:m.start()])
        out.append("(class %s %s\n      (circuit (use_layer %s)" % (m.group(1), " ".join(names), outer))
        pos = m.end()
    out.append(text[pos:])
    text = "".join(out)
    rule_txt = "(rule (width 150) (clearance 150))"
    extra = ("    (class Slow %s\n      (circuit (use_via \"Via[0-3]_400:200_um\") (use_layer %s))\n"
             "      %s\n    )\n"
             "    (class In2Plane %s\n      (circuit (use_layer F.Cu B.Cu))\n      %s\n    )\n"
             % (" ".join(q(n) for n in SLOW_NETS), slow_layers, rule_txt, " ".join(q(n) for n in plane_nets), rule_txt))
    # In2 keep-outs: the VDD island (module supply) and the PMIC corner (its 3V0 output feeds the plane
    # there) must not be crossed or fenced in by slow tracks; those nets surface before they get there.
    sys.path.insert(0, HERE)
    import build_pcb as BP
    ox, oy = BP.ORG
    vx0, vy0, vx1, vy1 = BP.VDD_REGION
    kos = [(vx0 - 0.6, vy0 - 0.6, vx1 + 0.6, vy1 + 0.6), IN2_PMIC_KEEPOUT]
    ko_txt = ""
    for x0, y0, x1, y1 in kos:
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        coords = "  ".join("%d %d" % (round((ox + x) * 1000), round(-(oy + y) * 1000)) for x, y in pts)
        ko_txt += '    (keepout "" (polygon In2.Cu 0  %s))\n' % coords
    gi = text.find("    (plane GND")
    text = text[:gi] + ko_txt + text[gi:]
    # insert the new classes right before the end of the network section
    k = text.find("(wiring")
    net_end = text.rfind(")", 0, k)
    text = text[:net_end] + extra + text[net_end:]
    return text


def _plane_poly(text, net, layer):
    m = re.search(r"\(plane %s \(polygon %s 0\s+([-\d\s]+)\)\)" % (re.escape(net), re.escape(layer)), text)
    if not m:
        raise SystemExit(f"plane {net} on {layer} not found in DSN")
    v = [int(x) for x in m.group(1).split()]
    return m, list(zip(v[0::2], v[1::2]))


def _split_in2(text, gap=300):
    m3, outer = _plane_poly(text, "3V0", "In2.Cu")
    _, vdd = _plane_poly(text, "VDD", "In2.Cu")
    X0, X1 = min(p[0] for p in outer), max(p[0] for p in outer)
    Yt, Yb = max(p[1] for p in outer), min(p[1] for p in outer)       # DSN y axis points up
    vx0, vx1 = min(p[0] for p in vdd), max(p[0] for p in vdd)
    vyt, vyb = max(p[1] for p in vdd), min(p[1] for p in vdd)
    if vx0 > X0 + 1:
        raise SystemExit("VDD region does not touch the plane edge; extend _split_in2 for an island")
    pts = [(X0, Yt), (X1, Yt), (X1, Yb), (X0, Yb), (X0, vyb - gap), (vx1 + gap, vyb - gap),
           (vx1 + gap, vyt + gap), (X0, vyt + gap), (X0, Yt)]
    coords = "  ".join(f"{x} {y}" for x, y in pts)
    return text[:m3.start()] + f"(plane 3V0 (polygon In2.Cu 0  {coords}))" + text[m3.end():]


def run_freerouting(jar, passes, out=ROUTED_DSN):
    if os.path.exists(out):
        os.remove(out)
    cmd = ["java", "-jar", jar, "-de", DSN, "-do", out, "-mp", str(passes)]
    if IN2_SIGNAL:
        cmd += ["-inc", "In2Plane"]          # 3V0 / VDD are not routed as traces (plane vias only)
    print("running:", " ".join(cmd), flush=True)
    log = open(os.path.join(OUT, "freerouting.log"), "w", encoding="utf-8")
    proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=OUT, timeout=3600)
    log.close()
    if not os.path.exists(out):
        raise SystemExit(f"Freerouting produced no output (exit {proc.returncode}); see out/freerouting.log")


def _key(kind, net, *geo):
    return (kind, net) + tuple(geo)


def snapshot_tracks(path):
    """Plain-data copy of every track/via on a board (no pcbnew objects kept alive)."""
    b = pcbnew.LoadBoard(path)
    out = []
    for t in b.GetTracks():
        if t.GetClass() == "PCB_VIA":
            p = t.GetPosition()
            out.append(("via", t.GetNetname(), p.x, p.y, t.GetWidth(pcbnew.F_Cu), t.GetDrillValue()))
        else:
            a, e = t.GetStart(), t.GetEnd()
            out.append(("trk", t.GetNetname(), a.x, a.y, e.x, e.y, t.GetWidth(), t.GetLayer()))
    return out


def _snap_key(item):
    if item[0] == "via":
        return ("via", item[1], item[2], item[3])
    a, e = (item[2], item[3]), (item[4], item[5])
    return ("trk", item[1], item[7], min(a, e), max(a, e))


def restore_fixed(board, snapshot):
    """Freerouting omits plane nets (GND, 3V0) from the session, so the import drops their copper.
    Copy back every pre-route track/via that is missing (they were fixed obstacles during routing)."""
    have = {_snap_key(it) for it in snapshot_tracks_of(board)}
    added = 0
    for it in snapshot:
        if _snap_key(it) in have:
            continue
        net = board.FindNet(it[1])
        if net is None:
            continue
        if it[0] == "via":
            n = pcbnew.PCB_VIA(board)
            n.SetPosition(pcbnew.VECTOR2I(it[2], it[3]))
            n.SetWidth(it[4])
            n.SetDrill(it[5])
        else:
            n = pcbnew.PCB_TRACK(board)
            n.SetStart(pcbnew.VECTOR2I(it[2], it[3]))
            n.SetEnd(pcbnew.VECTOR2I(it[4], it[5]))
            n.SetWidth(it[6])
            n.SetLayer(it[7])
        n.SetNet(net)
        n.SetLocked(True)
        board.Add(n)
        added += 1
    print(f"restored {added} pre-route tracks/vias dropped by the session import")


def snapshot_tracks_of(board):
    out = []
    for t in board.GetTracks():
        if t.GetClass() == "PCB_VIA":
            p = t.GetPosition()
            out.append(("via", t.GetNetname(), p.x, p.y))
        else:
            a, e = t.GetStart(), t.GetEnd()
            out.append(("trk", t.GetNetname(), a.x, a.y, e.x, e.y, 0, t.GetLayer()))
    return out


def post_route(board):
    """Widen the router's sub-minimum neck-downs and re-run the plane fan-out for plane-net pads
    (GND / 3V0 / VDD) whose vias the session dropped or the new routing cut off."""
    sys.path.insert(0, HERE)
    import build_pcb
    min_w = pcbnew.FromMM(0.1)
    widened = 0
    for t in board.GetTracks():
        if t.GetClass() != "PCB_VIA" and t.GetWidth() < min_w:
            t.SetWidth(min_w)
            widened += 1
    print(f"widened {widened} neck-down segments to 0.1 mm")
    build_pcb.os.environ.setdefault("PCB_DEBUG", "1")
    added = build_pcb.fanout(board)
    print(f"plane fan-out after routing: {added} vias")


def import_ses():
    snapshot = snapshot_tracks(os.path.join(OUT, "FYP_v1_unrouted.kicad_pcb"))
    board = pcbnew.LoadBoard(PCB)
    if not pcbnew.ImportSpecctraSES(board, SES):
        raise SystemExit("SES import failed")
    restore_fixed(board, snapshot)
    post_route(board)
    pcbnew.SaveBoard(PCB, board)
    # zone filling a board modified this heavily in memory segfaults; reload from disk first
    board = pcbnew.LoadBoard(PCB)
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(PCB, board)


_LAYERS = {"F.Cu": pcbnew.F_Cu, "B.Cu": pcbnew.B_Cu, "In1.Cu": pcbnew.In1_Cu, "In2.Cu": pcbnew.In2_Cu}


def _intersect(l1, l2):
    """Intersection of two infinite lines given by point pairs (KiCad nm ints), or None if parallel."""
    (x1, y1), (x2, y2) = l1
    (x3, y3), (x4, y4) = l2
    d = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if d == 0:
        return None
    a = x1 * y2 - y1 * x2
    b = x3 * y4 - y3 * x4
    return (int(round((a * (x3 - x4) - (x1 - x2) * b) / d)), int(round((a * (y3 - y4) - (y1 - y2) * b) / d)))


def _wiring_items(path):
    """Parse the (wiring ...) section of a Specctra DSN into plain tuples.
    Handles both '(path L W x y x y ...)' polylines and Freerouting's
    '(polyline_path L W xa ya xb yb ...)' segment lists; net names may be quoted or bare."""
    sys.path.insert(0, HERE)
    import kicadgen as k
    with open(path, encoding="utf-8") as f:
        text = f.read()
    i = text.index("(wiring")
    depth, j = 0, i
    while True:
        depth += (text[j] == "(") - (text[j] == ")")
        j += 1
        if depth == 0:
            break
    root = k.parse_sexpr(text[i:j])[0]
    um = lambda v: int(round(float(v) * 1000))            # um -> KiCad nm
    segs, vias = [], []
    for node in root[1:]:
        if not isinstance(node, list) or not node:
            continue
        net = next((str(c[1]) for c in node if isinstance(c, list) and c and c[0] == "net"), None)
        if node[0] == "wire":
            for c in node:
                if isinstance(c, list) and c and c[0] in ("path", "polyline_path"):
                    layer, width, nums = str(c[1]), um(c[2]), [um(v) for v in c[3:]]
                    if c[0] == "polyline_path":
                        # Freerouting polyline: a list of LINES (two points each); the corners are the
                        # intersections of consecutive lines (first/last lines are end caps)
                        lines = [((nums[q], -nums[q + 1]), (nums[q + 2], -nums[q + 3])) for q in range(0, len(nums) - 3, 4)]
                        pts = []
                        for l1, l2 in zip(lines, lines[1:]):
                            q = _intersect(l1, l2)
                            if q is not None and (not pts or q != pts[-1]):
                                pts.append(q)
                        pairs = list(zip(pts, pts[1:]))
                    else:
                        pts = [(nums[q], -nums[q + 1]) for q in range(0, len(nums) - 1, 2)]
                        pairs = list(zip(pts, pts[1:]))
                    for a_, b_ in pairs:
                        if abs(a_[0] - b_[0]) + abs(a_[1] - b_[1]) > 1000:     # drop sub-micron stubs
                            segs.append((net, layer, width, a_, b_))
        elif node[0] == "via":
            size = re.search(r"_(\d+):(\d+)_um", str(node[1]))
            if size:
                vias.append((net, um(node[2]), -um(node[3]), int(size.group(1)) * 1000, int(size.group(2)) * 1000))
    return segs, vias


UNLOCK = os.environ.get("RP_UNLOCK") == "1"
FIXED_NETS = {"GND", "3V0", "VDD", "/U_Power_Management/SW1", "/U_Power_Management/SW2"}
# extra nets to keep locked in RP_UNLOCK mode (e.g. fine-pitch escapes routed with the 0.1 mm rule,
# which Freerouting does not know about), comma-separated short or full names
FIXED_NETS |= {n for n in os.environ.get("RP_LOCK_NETS", "").split(",") if n}


def _fixed(net):
    return net in FIXED_NETS or net.split("/")[-1] in FIXED_NETS


def import_dsn_wiring():
    """Add every wire/via from Freerouting's routed DSN that the board does not have yet.
    (The SES session omits plane nets such as GND/3V0, so their fan-out vias would be lost.)"""
    segs, vias = _wiring_items(ROUTED_DSN)
    board = pcbnew.LoadBoard(PCB)
    if UNLOCK:          # the routed DSN holds the complete wiring of every movable net: replace it
        old = [t for t in board.GetTracks() if not _fixed(t.GetNetname())]
        for t in old:
            board.Delete(t)
        print(f"removed {len(old)} movable segments/vias before import")
    have = {_snap_key(it) for it in snapshot_tracks_of(board)}
    added = 0
    for net, layer, width, a_, b_ in segs:
        ni = board.FindNet(net)
        if ni is None or layer not in _LAYERS:
            continue
        item = ("trk", net, a_[0], a_[1], b_[0], b_[1], 0, _LAYERS[layer])
        if _snap_key(item) in have:
            continue
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(*a_))
        t.SetEnd(pcbnew.VECTOR2I(*b_))
        t.SetWidth(width)
        t.SetLayer(_LAYERS[layer])
        t.SetNet(ni)
        board.Add(t)
        have.add(_snap_key(item))
        added += 1
    existing = [(t.GetPosition().x, t.GetPosition().y) for t in board.GetTracks() if t.GetClass() == "PCB_VIA"]
    tol = pcbnew.FromMM(0.01)
    for net, x, y, dia, drill in vias:
        ni = board.FindNet(net)
        if ni is None or any(abs(x - ex) <= tol and abs(y - ey) <= tol for ex, ey in existing):
            continue                                  # same via re-emitted with sub-micron rounding
        existing.append((x, y))
        v = pcbnew.PCB_VIA(board)
        v.SetPosition(pcbnew.VECTOR2I(x, y))
        v.SetWidth(dia)
        v.SetDrill(drill)
        v.SetNet(ni)
        board.Add(v)
        have.add(_snap_key(("via", net, x, y)))
        added += 1
    print(f"imported {added} routed segments/vias ({len(segs)} segments, {len(vias)} vias in file)")
    post_route(board)
    pcbnew.SaveBoard(PCB, board)
    board = pcbnew.LoadBoard(PCB)              # reload before filling (in-memory fill segfaults)
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(PCB, board)


def main():
    jar = sys.argv[1]
    passes = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    os.makedirs(OUT, exist_ok=True)
    shutil.copy(PCB, os.path.join(OUT, "FYP_v1_unrouted.kicad_pcb"))
    export_dsn()
    run_freerouting(jar, passes)
    import_dsn_wiring()
    print("routed board saved:", PCB)


if __name__ == "__main__":
    main()
