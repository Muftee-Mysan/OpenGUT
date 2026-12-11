"""Route a few slow control nets partly on In2.Cu (the 3V0 plane layer).

Approved 2026-12-01 for nRESET, I2C_SCL and PMIC_INT only: they are static / slow, so a short run on
In2 is harmless, and the In1 GND plane stays solid. The 3V0 pour on In2 clears around these tracks on
refill. The In2 path keeps out of the VDD island (module supply), the antenna keep-out and the edge.

Each disconnected pair of clusters is joined as: [existing via | new outer-layer stub + via] -> In2 track
-> [via | stub + via]. Run with KiCad's Python:
  "C:/Program Files/KiCad/9.0/bin/python.exe" scripts/in2_route.py [net ...]
"""
import heapq
import math
import os
import sys

os.environ["FR_NO_RIPUP"] = "1"          # the stubs must not disturb existing routes
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np        # noqa: E402
import pcbnew             # noqa: E402
import finish_route as FR  # noqa: E402
import build_pcb as B      # noqa: E402

RES = 0.05
# 2026-12-01: also usable on In1 (RL_LAYER=In1, user-approved for the last connections only). On In1
# the mics, the ADAU7002 and the PMIC switch loops are kept out so they keep solid GND underneath.
LAYER = os.environ.get("RL_LAYER", "In2")
LID = pcbnew.In1_Cu if LAYER == "In1" else pcbnew.In2_Cu
POWER_NETS = {"VBUS", "VSYS", "VBAT", "3V0_SD", "VBUSOUT", "VDD"}
IN1_KEEPOUT_FPS = ("MK1", "MK2", "MK3", "MK4", "IC3", "L1", "L2")
W_IN2 = 0.15            # signal track width on the inner layer
CLR = 0.2               # In2 track -> other-net via / pad copper
HOLE_CLR = 0.25         # In2 track -> any drilled hole
EDGE = 0.4
DEFAULT_NETS = ["nRESET", "I2C_SCL", "PMIC_INT"]
DONE = set()


def full_name(board, short):
    for n in board.GetNetsByName().keys():
        s = str(n)
        if s == short or s.split("/")[-1] == short:
            return s
    raise SystemExit(f"net {short} not found")


def vias_of(cluster):
    return [o for o in cluster if o.GetClass() == "PCB_VIA"]


def cluster_with(board, net, item):
    key = item.m_Uuid.AsString()
    for c in FR.clusters(board, net):
        if any(o.m_Uuid.AsString() == key for o in c):
            return c
    return None


def in2_obstacles(board, net, win):
    """Boolean grid (window, board-local mm) of cells an In2 centre-line of `net` may not use."""
    x0, y0, x1, y1 = win
    xs = np.arange(x0, x1 + 1e-9, RES)
    ys = np.arange(y0, y1 + 1e-9, RES)
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    hard = np.zeros(X.shape, bool)
    r = W_IN2 / 2
    ox, oy = B.ORG

    def circle(cx, cy, rad):
        nonlocal hard
        hard |= np.hypot(X - cx, Y - cy) < rad

    for t in board.GetTracks():
        p = t.GetPosition()
        if t.GetClass() == "PCB_VIA":
            cx, cy = pcbnew.ToMM(p.x) - ox, pcbnew.ToMM(p.y) - oy
            if t.GetNetname() == net:
                continue
            circle(cx, cy, max(pcbnew.ToMM(t.GetWidth(LID)) / 2 + CLR,
                               pcbnew.ToMM(t.GetDrillValue()) / 2 + HOLE_CLR) + r)
        elif t.GetLayer() == LID and t.GetNetname() != net:
            a, b = t.GetStart(), t.GetEnd()
            ax, ay = pcbnew.ToMM(a.x) - ox, pcbnew.ToMM(a.y) - oy
            bx, by = pcbnew.ToMM(b.x) - ox, pcbnew.ToMM(b.y) - oy
            vx, vy = bx - ax, by - ay
            L2 = vx * vx + vy * vy
            tt = np.clip(((X - ax) * vx + (Y - ay) * vy) / L2, 0, 1) if L2 > 0 else 0
            hard |= np.hypot(X - (ax + tt * vx), Y - (ay + tt * vy)) < pcbnew.ToMM(t.GetWidth()) / 2 + CLR + r
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            if pad.GetDrillSize().x <= 0:
                continue
            c = pad.GetPosition()
            cx, cy = pcbnew.ToMM(c.x) - ox, pcbnew.ToMM(c.y) - oy
            rad = pcbnew.ToMM(max(pad.GetDrillSize().x, pad.GetDrillSize().y)) / 2 + HOLE_CLR
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_PTH and pad.GetNetname() != net:
                rad = max(rad, pcbnew.ToMM(max(pad.GetSize().x, pad.GetSize().y)) / 2 + CLR)
            circle(cx, cy, rad + r)
    # keep-outs that forbid tracks (antenna area etc.), the VDD island and the board edge
    zones = list(board.Zones()) + [z for fp in board.GetFootprints() for z in fp.Zones()]
    for z in zones:
        if z.GetIsRuleArea() and z.GetDoNotAllowTracks() and z.IsOnLayer(LID):
            bb = z.Outline().BBox()
            hard |= ((X > pcbnew.ToMM(bb.GetLeft()) - ox - r) & (X < pcbnew.ToMM(bb.GetRight()) - ox + r) &
                     (Y > pcbnew.ToMM(bb.GetTop()) - oy - r) & (Y < pcbnew.ToMM(bb.GetBottom()) - oy + r))
    ax0, ay0, ax1, ay1 = B.ANTENNA_KEEPOUT
    hard |= (X > ax0 - 0.3) & (X < ax1 + 0.3) & (Y > ay0 - 0.3) & (Y < ay1 + 0.3)
    if LAYER == "In2" and net.split("/")[-1] != "VDD":     # VDD itself may (and should) enter its island
        vx0, vy0, vx1, vy1 = B.VDD_REGION
        hard |= (X > vx0 - 0.5) & (X < vx1 + 0.5) & (Y > vy0 - 0.5) & (Y < vy1 + 0.5)
    else:
        for fp in board.GetFootprints():
            if fp.GetReference() in IN1_KEEPOUT_FPS:
                for cl in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
                    cy = fp.GetCourtyard(cl)
                    if cy.OutlineCount():
                        bb = cy.BBox()
                        hard |= ((X > pcbnew.ToMM(bb.GetLeft()) - ox - 0.5 - r) & (X < pcbnew.ToMM(bb.GetRight()) - ox + 0.5 + r) &
                                 (Y > pcbnew.ToMM(bb.GetTop()) - oy - 0.5 - r) & (Y < pcbnew.ToMM(bb.GetBottom()) - oy + 0.5 + r))
    hard |= (X < EDGE) | (X > B.W - EDGE) | (Y < EDGE) | (Y > B.H - EDGE)
    return hard, xs, ys


def astar2d(hard, start, goal):
    nx, ny = hard.shape
    dirs = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
            (1, 1, 1.414), (1, -1, 1.414), (-1, 1, 1.414), (-1, -1, 1.414)]
    gi, gj = goal
    h = lambda i, j: math.hypot(i - gi, j - gj)
    best = {start: 0.0}
    prev = {}
    pq = [(h(*start), 0.0, start, None)]
    while pq:
        f, g, cur, d0 = heapq.heappop(pq)
        if cur == goal:
            path = [cur]
            while cur in prev:
                cur = prev[cur]
                path.append(cur)
            return path[::-1]
        if g > best.get(cur, 1e18):
            continue
        i, j = cur
        for di, dj, c in dirs:
            ni, nj = i + di, j + dj
            if 0 <= ni < nx and 0 <= nj < ny and not hard[ni, nj]:
                ng = g + c + (0.3 if d0 not in (None, (di, dj)) else 0.0)
                if ng < best.get((ni, nj), 1e18):
                    best[(ni, nj)] = ng
                    prev[(ni, nj)] = cur
                    heapq.heappush(pq, (ng + h(ni, nj), ng, (ni, nj), (di, dj)))
    return None


def corners(path):
    out = [path[0]]
    for k in range(1, len(path) - 1):
        d1 = (path[k][0] - path[k - 1][0], path[k][1] - path[k - 1][1])
        d2 = (path[k + 1][0] - path[k][0], path[k + 1][1] - path[k][1])
        if d1 != d2:
            out.append(path[k])
    out.append(path[-1])
    return out


def via_xy(v):
    p = v.GetPosition()
    return pcbnew.ToMM(p.x) - B.ORG[0], pcbnew.ToMM(p.y) - B.ORG[1]


def ensure_via(board, R, net, cluster):
    v = vias_of(cluster)
    if v:
        return v
    anchor = next(o for o in cluster if o.GetClass() == "PAD") if any(o.GetClass() == "PAD" for o in cluster) else cluster[0]
    if R.via_stub(net, cluster) is None:
        return []
    c = cluster_with(board, net, anchor)
    return vias_of(c) if c else []


def route_net(board, short):
    global W_IN2
    net = full_name(board, short)
    W_IN2 = 0.3 if short in POWER_NETS else 0.15
    for _ in range(6):
        R = FR.Router(board)
        cl = FR.clusters(board, net)
        if len(cl) < 2:
            print(f"{short}: connected")
            return True
        best = None
        for a in range(len(cl)):
            for b in range(a + 1, len(cl)):
                d = min(math.hypot(x.GetPosition().x - y.GetPosition().x, x.GetPosition().y - y.GetPosition().y)
                        for x in cl[a] for y in cl[b])
                if best is None or d < best[0]:
                    best = (d, a, b)
        ca, cb = cl[best[1]], cl[best[2]]
        anchor_b = cb[0]
        va = ensure_via(board, R, net, ca)
        cb = cluster_with(board, net, anchor_b) or cb
        vb = ensure_via(board, FR.Router(board), net, cb)
        if not va or not vb:
            print(f"{short}: no room for an end via ({'A' if not va else 'B'})")
            return False
        pa, pb = min(((x, y) for x in va for y in vb), key=lambda p: math.dist(via_xy(p[0]), via_xy(p[1])))
        (ax, ay), (bx, by) = via_xy(pa), via_xy(pb)
        key = tuple(sorted([(round(ax, 2), round(ay, 2)), (round(bx, 2), round(by, 2))]))
        if key in DONE:          # FR.clusters does not see In2 copper: never add the same link twice
            break
        DONE.add(key)
        win = (0.0, 0.0, B.W, B.H)   # whole board: paths may have to detour round the VDD island
        hard, xs, ys = in2_obstacles(board, net, win)
        s = (int(round((ax - win[0]) / RES)), int(round((ay - win[1]) / RES)))
        g = (int(round((bx - win[0]) / RES)), int(round((by - win[1]) / RES)))
        for (i, j) in (s, g):                      # the via centres themselves are ours
            hard[max(0, i - 3):i + 4, max(0, j - 3):j + 4] = False
        path = astar2d(hard, s, g)
        if not path:
            print(f"{short}: no {LAYER} path between ({ax:.1f},{ay:.1f}) and ({bx:.1f},{by:.1f})")
            return False
        pts = [(float(xs[i]), float(ys[j])) for i, j in corners(path)]
        pts[0], pts[-1] = (ax, ay), (bx, by)
        ni = board.FindNet(net)
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            t = pcbnew.PCB_TRACK(board)
            t.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(x1 + B.ORG[0]), pcbnew.FromMM(y1 + B.ORG[1])))
            t.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(x2 + B.ORG[0]), pcbnew.FromMM(y2 + B.ORG[1])))
            t.SetWidth(pcbnew.FromMM(W_IN2))
            t.SetLayer(LID)
            t.SetNet(ni)
            board.Add(t)
        board.BuildConnectivity()
        print(f"{short}: {LAYER} link ({ax:.1f},{ay:.1f}) -> ({bx:.1f},{by:.1f}), {len(pts) - 1} segments")
    return len(FR.clusters(board, net)) < 2


def main(nets):
    board = pcbnew.LoadBoard(FR.PCB)
    board.BuildConnectivity()
    for n in nets:
        route_net(board, n)
    pcbnew.SaveBoard(FR.PCB, board)
    board = pcbnew.LoadBoard(FR.PCB)
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(FR.PCB, board)


if __name__ == "__main__":
    main(sys.argv[1:] or DEFAULT_NETS)
