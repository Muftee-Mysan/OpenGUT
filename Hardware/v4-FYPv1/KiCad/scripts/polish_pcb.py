"""Finishing pass after routing: GND stitching vias + zone refill.

Run with KiCad's Python after finish_route.py:
  "C:/Program Files/KiCad/9.0/bin/python.exe" scripts/polish_pcb.py [pitch_mm]

A GND via (0.5/0.25 mm, the plane fan-out size) is added on a grid wherever the point lies inside
the FILLED top AND bottom GND pours, keeps >= CLR from every other-net copper item, stays out of
all footprint courtyards (both sides), the antenna keep-out and the board-edge margin, and is not
too close to an existing via. This ties the outer GND pours to the In1 GND plane so return current
has a short path everywhere, and kills floating pour fingers.
"""
import math
import os
import sys

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_pcb as B  # noqa: E402

PCB = B.PCB
VIA_D, VIA_DRILL = 0.5, 0.25
CLR = 0.25            # via copper -> other-net copper (rules: 0.15; keep extra for a clean look)
EDGE = 0.8            # via centre -> board edge
MIN_VIA_GAP = 1.2     # centre distance to any existing via
mm = pcbnew.FromMM


def to_mm(v):
    return pcbnew.ToMM(v)


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy)


def main(pitch):
    board = pcbnew.LoadBoard(PCB)
    # outer GND pours: drop isolated scraps that no via/pad ties to GND (clean finish, no floating copper)
    for z in board.Zones():
        if z.GetNetname() == "GND" and not z.GetIsRuleArea():
            z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    board.BuildConnectivity()
    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())
    gnd = board.FindNet("GND")
    gz = {pcbnew.F_Cu: [], pcbnew.B_Cu: []}
    for z in board.Zones():
        if z.GetNetname() == "GND":
            for lid in (pcbnew.F_Cu, pcbnew.B_Cu):
                if z.IsOnLayer(lid):
                    gz[lid].append(z)

    ox, oy = B.ORG
    # obstacles (mm, board-page coordinates)
    segs, circles, boxes, vias = [], [], [], []
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T:
            p = t.GetPosition()
            vias.append((to_mm(p.x), to_mm(p.y)))
            if t.GetNetCode() != gnd.GetNetCode():
                circles.append((to_mm(p.x), to_mm(p.y), to_mm(t.GetWidth(pcbnew.F_Cu)) / 2))
        elif t.GetNetCode() != gnd.GetNetCode():
            s, e = t.GetStart(), t.GetEnd()
            segs.append((to_mm(s.x), to_mm(s.y), to_mm(e.x), to_mm(e.y), to_mm(t.GetWidth()) / 2))
    for fp in board.GetFootprints():
        for lid in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
            cy = fp.GetCourtyard(lid)
            if cy.OutlineCount():
                bb = cy.BBox()
                boxes.append((to_mm(bb.GetLeft()), to_mm(bb.GetTop()), to_mm(bb.GetRight()), to_mm(bb.GetBottom())))
        for pad in fp.Pads():
            bb = pad.GetBoundingBox()
            if pad.GetNetCode() != gnd.GetNetCode() or pad.HasHole():
                boxes.append((to_mm(bb.GetLeft()) - 0.1, to_mm(bb.GetTop()) - 0.1,
                              to_mm(bb.GetRight()) + 0.1, to_mm(bb.GetBottom()) + 0.1))
    ax0, ay0, ax1, ay1 = B.ANTENNA_KEEPOUT
    boxes.append((ox + ax0 - 0.5, oy + ay0 - 0.5, ox + ax1 + 0.5, oy + ay1 + 0.5))

    r = VIA_D / 2
    added = 0
    n = int(B.W / pitch)
    for i in range(n + 1):
        for j in range(n + 1):
            x = ox + EDGE + i * (B.W - 2 * EDGE) / n
            y = oy + EDGE + j * (B.H - 2 * EDGE) / n
            pt = pcbnew.VECTOR2I(mm(x), mm(y))
            if not all(any(z.HitTestFilledArea(lid, pt, mm(r + 0.05)) for z in gz[lid]) for lid in gz):
                continue
            if any(b[0] - r <= x <= b[2] + r and b[1] - r <= y <= b[3] + r for b in boxes):
                continue
            if any(math.hypot(x - vx, y - vy) < MIN_VIA_GAP for vx, vy in vias):
                continue
            if any(math.hypot(x - cx, y - cy) < cr + r + CLR for cx, cy, cr in circles):
                continue
            if any(seg_dist(x, y, a, b_, c, d) < w + r + CLR for a, b_, c, d, w in segs):
                continue
            v = pcbnew.PCB_VIA(board)
            v.SetPosition(pt)
            v.SetWidth(mm(VIA_D))
            v.SetDrill(mm(VIA_DRILL))
            v.SetNet(gnd)
            board.Add(v)
            vias.append((x, y))
            added += 1
    board.BuildConnectivity()
    filler.Fill(board.Zones())
    pcbnew.SaveBoard(PCB, board)
    print(f"stitching vias added: {added} (pitch {pitch} mm)")


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 2.5)
