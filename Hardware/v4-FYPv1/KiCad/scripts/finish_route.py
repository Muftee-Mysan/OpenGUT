"""Finish routing what the autorouter left: grid A* with rip-up-and-reroute on the real board geometry.

Run with KiCad's Python after route_pcb.py and a DRC (scripts/pcb_check.sh writes out/drc.json):
  "C:/Program Files/KiCad/9.0/bin/python.exe" scripts/finish_route.py

Obstacles: pads, keep-outs, the board edge and LOCKED copper (hand-routed loops, plane fan-out) are
hard. Other nets' unlocked routes are soft: a path may cross them at a cost, and the crossed nets
are ripped up and re-queued (nets ripped repeatedly get more expensive, so the process converges).
- signal nets (and VDD / 3V0_SD etc.) are routed cluster to cluster until each net is one piece;
- GND / 3V0 clusters with no via get a short stub to a legal via spot inside their plane;
- GND pour islands with no via get a stitching via.
Clearances follow the project rules (0.15 mm copper, 0.25 mm to holes, 0.3 mm to the edge).
"""
import heapq
import json
import math
import os
import sys
from collections import defaultdict

import numpy as np
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_pcb as B  # noqa: E402  (board geometry constants, netclass patterns)

PROJ = os.path.dirname(HERE)
PCB = os.path.join(PROJ, "FYP_v1.kicad_pcb")
DRC = os.path.join(PROJ, "out", "drc.json")
ORG, W, H = B.ORG, B.W, B.H

RES = 0.05                      # grid pitch, mm
CLR = 0.15                      # copper clearance
CLR_FINE = 0.1                  # inside fine-pitch courtyards (FYP_v1.kicad_dru)
FINE_FPS = {"MK1", "MK2", "MK3", "MK4", "IC2", "IC3", "U1", "IC1"}
HOLE_CLR = 0.25                 # copper / hole to hole
EDGE_CLR = 0.3
VIA_D, VIA_DRILL = 0.4, 0.2
VIA_PLANE_NETS = ("GND", "3V0")         # connect to their plane with a via
HARD_NETS = ("GND", "3V0", "VDD")       # plane-net copper is never ripped up
NX, NY = int(round(W / RES)) + 1, int(round(H / RES)) + 1
XS = np.arange(NX) * RES
YS = np.arange(NY) * RES
FULL = (0, 0, NX, NY)
NO_RIPUP = os.environ.get("FR_NO_RIPUP") == "1"   # route only into free space
SOFT_COST = float(os.environ.get("FR_SOFT", "40"))                # extra cost per cell crossing another net's unlocked route
VIA_COST = 14.0
TURN_COST = 0.4
DIRS = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
        (1, 1, 1.414), (1, -1, 1.414), (-1, 1, 1.414), (-1, -1, 1.414)]


def nm(v_mm, axis):
    return int(round((v_mm + ORG[axis]) * 1e6))


def mm(v_nm, axis):
    return v_nm / 1e6 - ORG[axis]


def track_width(net):
    cls = {pat: c for c, pat in B.NETCLASS_PATTERNS}.get(net)
    if cls in ("Power", "Switch"):
        return 0.3
    if cls == "USB":
        return 0.2
    return 0.15


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------------------
# Geometry database
# ---------------------------------------------------------------------------
class Geo:
    """shapes: [net, layers, kind, data, locked, obj];  holes: [x, y, r, net, locked, obj]"""

    def __init__(self, board):
        self.board = board
        self.shapes, self.holes, self.keepouts = [], [], []
        self.fine = {"F": [], "B": []}          # courtyard boxes where 0.1 mm clearance is allowed
        for fp in board.GetFootprints():
            if fp.GetReference() in FINE_FPS:
                for L, lid in (("F", pcbnew.F_CrtYd), ("B", pcbnew.B_CrtYd)):
                    cy = fp.GetCourtyard(lid)
                    if cy.OutlineCount():
                        bb = cy.BBox()
                        self.fine[L].append((mm(bb.GetLeft(), 0), mm(bb.GetTop(), 1), mm(bb.GetRight(), 0), mm(bb.GetBottom(), 1)))
        for fp in board.GetFootprints():
            for p in fp.Pads():
                self.add_pad(p)
            for z in fp.Zones():
                self.add_keepout(z)
        for z in board.Zones():
            self.add_keepout(z)
        for t in board.GetTracks():
            self.add_track(t)

    def add_pad(self, p):
        net = p.GetNetname()
        layers = {L for L, lid in (("F", pcbnew.F_Cu), ("B", pcbnew.B_Cu)) if p.IsOnLayer(lid)}
        c = p.GetPosition()
        if p.GetDrillSize().x > 0:
            self.holes.append([mm(c.x, 0), mm(c.y, 1), p.GetDrillSize().x / 2e6, net, True, None])
            if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH:
                layers = {"F", "B"}
        if not layers:
            return
        if p.GetShape() == pcbnew.PAD_SHAPE_CIRCLE:
            d = (mm(c.x, 0), mm(c.y, 1), p.GetSize().x / 2e6)
            self.shapes.append([net, layers, "circle", d, True, None])
        else:
            bb = p.GetBoundingBox()
            d = (mm(bb.GetLeft(), 0), mm(bb.GetTop(), 1), mm(bb.GetRight(), 0), mm(bb.GetBottom(), 1))
            self.shapes.append([net, layers, "rect", d, True, None])

    def add_track(self, t):
        net = t.GetNetname()
        locked = t.IsLocked()
        if t.GetClass() == "PCB_VIA":
            p = t.GetPosition()
            self.shapes.append([net, {"F", "B"}, "circle", (mm(p.x, 0), mm(p.y, 1), t.GetWidth(pcbnew.F_Cu) / 2e6), locked, t])
            self.holes.append([mm(p.x, 0), mm(p.y, 1), t.GetDrillValue() / 2e6, net, locked, t])
        else:
            L = ("F" if t.GetLayer() == pcbnew.F_Cu else "B" if t.GetLayer() == pcbnew.B_Cu
                 else "I" if t.GetLayer() in (pcbnew.In1_Cu, pcbnew.In2_Cu) else None)       # "I": In2 tracks block vias only
            if L:
                a, b = t.GetStart(), t.GetEnd()
                d = (mm(a.x, 0), mm(a.y, 1), mm(b.x, 0), mm(b.y, 1), t.GetWidth() / 2e6)
                self.shapes.append([net, {L}, "seg", d, locked, t])

    def add_keepout(self, z):
        if z.GetIsRuleArea():
            bb = z.Outline().BBox()
            self.keepouts.append((mm(bb.GetLeft(), 0), mm(bb.GetTop(), 1), mm(bb.GetRight(), 0), mm(bb.GetBottom(), 1),
                                  z.GetDoNotAllowTracks(), z.GetDoNotAllowVias()))

    def remove_objs(self, objs):
        ids = {id(o) for o in objs}
        keys = {(o.m_Uuid.AsString()) for o in objs}
        self.shapes = [s for s in self.shapes if s[5] is None or s[5].m_Uuid.AsString() not in keys]
        self.holes = [h for h in self.holes if h[5] is None or h[5].m_Uuid.AsString() not in keys]
        for o in objs:
            self.board.Delete(o)

    def unlocked_of(self, net):
        seen, out = set(), []
        for s in self.shapes:
            o = s[5]
            if o is not None and not s[4] and s[0] == net and o.m_Uuid.AsString() not in seen:
                seen.add(o.m_Uuid.AsString()); out.append(o)
        return out

    # -- rasterise (each shape only over its own small slice) -------------------
    @staticmethod
    def _slice(x0, y0, x1, y1, win):
        i0, j0, i1, j1 = win
        a = max(i0, int(math.floor(x0 / RES))); b = min(i1, int(math.ceil(x1 / RES)) + 1)
        c = max(j0, int(math.floor(y0 / RES))); d = min(j1, int(math.ceil(y1 / RES)) + 1)
        if a >= b or c >= d:
            return None
        X, Y = np.meshgrid(XS[a:b], YS[c:d], indexing="ij")
        return (a - i0, b - i0, c - j0, d - j0, X, Y)

    def _mark(self, m, kind, d, rr, win, value=True):
        if kind == "circle":
            cx, cy, rc = d
            sl = self._slice(cx - rc - rr, cy - rc - rr, cx + rc + rr, cy + rc + rr, win)
            if sl:
                a, b, c, e, X, Y = sl
                m[a:b, c:e] |= np.hypot(X - cx, Y - cy) < rc + rr
        elif kind == "rect":
            ax, ay, bx, by = d
            sl = self._slice(ax - rr, ay - rr, bx + rr, by + rr, win)
            if sl:
                a, b, c, e, X, Y = sl
                dx = np.maximum(np.maximum(ax - X, 0), X - bx)
                dy = np.maximum(np.maximum(ay - Y, 0), Y - by)
                m[a:b, c:e] |= np.hypot(dx, dy) < rr
        else:
            ax, ay, bx, by, rs = d
            R = rs + rr
            sl = self._slice(min(ax, bx) - R, min(ay, by) - R, max(ax, bx) + R, max(ay, by) + R, win)
            if sl:
                a, b, c, e, X, Y = sl
                vx, vy = bx - ax, by - ay
                L2 = vx * vx + vy * vy
                t = np.clip(((X - ax) * vx + (Y - ay) * vy) / L2, 0, 1) if L2 > 0 else 0
                m[a:b, c:e] |= np.hypot(X - (ax + t * vx), Y - (ay + t * vy)) < R

    def grids(self, net, layer, r, win, hole_r=None, vias=False):
        """(hard, soft, soft_nets): hard = illegal for a centre-line of half-width r; soft = cells only
        blocked by other nets' unlocked routes; soft_nets = list of (net, mask) for rip-up bookkeeping."""
        shape = (win[2] - win[0], win[3] - win[1])
        hard = np.zeros(shape, bool)
        soft_by_net = {}
        X, Y = np.meshgrid(XS[win[0]:win[2]], YS[win[1]:win[3]], indexing="ij")
        fine = np.zeros(shape, bool)
        for ax, ay, bx, by in self.fine.get(layer, []):
            fine |= (X >= ax) & (X <= bx) & (Y >= ay) & (Y <= by)
        use_fine = fine.any()
        for snet, layers, kind, d, locked, obj in self.shapes:
            if snet == net or layer not in layers:
                continue
            m_n = np.zeros(shape, bool)
            hole_min = (hole_r + HOLE_CLR) if (vias and hole_r is not None) else 0.0   # via hole -> copper
            self._mark(m_n, kind, d, max(r + CLR, hole_min), win)
            if use_fine:                       # 0.1 mm is enough inside fine-pitch courtyards
                m_f = np.zeros(shape, bool)
                self._mark(m_f, kind, d, max(r + CLR_FINE, hole_min), win)
                m_n = (m_n & ~fine) | m_f
            if locked or snet in HARD_NETS:
                hard |= m_n
            else:
                m = soft_by_net.get(snet)
                if m is None:
                    m = soft_by_net[snet] = np.zeros(shape, bool)
                m |= m_n
        hr = HOLE_CLR + (hole_r if hole_r is not None else r)
        for hx, hy, rh, hnet, locked, obj in self.holes:
            if hnet == net and not vias:
                continue
            if locked or hnet == net or hnet in HARD_NETS:
                self._mark(hard, "circle", (hx, hy, rh), hr, win)
            else:
                m = soft_by_net.get(hnet)
                if m is None:
                    m = soft_by_net[hnet] = np.zeros(shape, bool)
                self._mark(m, "circle", (hx, hy, rh), hr, win)
        for ax, ay, bx, by, no_t, no_v in self.keepouts:
            if (vias and no_v) or (not vias and no_t):
                hard |= (X > ax - r - 0.05) & (X < bx + r + 0.05) & (Y > ay - r - 0.05) & (Y < by + r + 0.05)
        e = EDGE_CLR + r
        hard |= (X < e) | (X > W - e) | (Y < e) | (Y > H - e)
        cr = B.CORNER_R
        for cx, cy in ((cr, cr), (W - cr, cr), (cr, H - cr), (W - cr, H - cr)):
            inq = (((X < cr) | (X > W - cr)) & ((Y < cr) | (Y > H - cr)))
            hard |= inq & (np.hypot(X - cx, Y - cy) > cr - e)
        soft = np.zeros(shape, bool)
        for m in soft_by_net.values():
            soft |= m
        return hard, soft & ~hard, soft_by_net

    def via_legal(self, net, win):
        """(hard_ok, soft_ok_nets): where a via of `net` may go ignoring / including soft routes."""
        rv = VIA_D / 2
        hF, sF, nF = self.grids(net, "F", rv, win, hole_r=rv, vias=True)
        hB, sB, nB = self.grids(net, "B", rv, win, hole_r=rv, vias=True)
        hI, sI, _ = self.grids(net, "I", rv, win, hole_r=rv, vias=True)
        hard = hF | hB | hI | sI          # never drop a via onto another net's In2 track
        if net in ("GND", "3V0", "VDD"):
            X, Y = np.meshgrid(XS[win[0]:win[2]], YS[win[1]:win[3]], indexing="ij")
            vx0, vy0, vx1, vy1 = B.VDD_REGION
            in_vdd = (X > vx0 + 0.5) & (X < vx1 - 0.5) & (Y > vy0 + 0.5) & (Y < vy1 - 0.5)
            near_vdd = (X > vx0 - 0.6) & (X < vx1 + 0.6) & (Y > vy0 - 0.6) & (Y < vy1 + 0.6)
            if net == "VDD":
                hard |= ~in_vdd
            elif net == "3V0":
                hard |= near_vdd
        soft_nets = defaultdict(lambda: None)
        for dct in (nF, nB):
            for k, m in dct.items():
                soft_nets[k] = m if soft_nets[k] is None else (soft_nets[k] | m)
        if NO_RIPUP:                           # vias may not sit on other nets' routes either
            return ~hard & ~(sF | sB), {}, np.zeros_like(sF)
        return ~hard, dict(soft_nets), sF | sB


# ---------------------------------------------------------------------------
# connectivity (per net): union of pads / tracks / vias that touch
# ---------------------------------------------------------------------------
def net_items(board, net):
    items = []
    for fp in board.GetFootprints():
        for p in fp.Pads():
            if p.GetNetname() == net:
                items.append(p)
    for t in board.GetTracks():
        if t.GetNetname() == net and t.GetLayer() in (pcbnew.F_Cu, pcbnew.B_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu) or \
           (t.GetNetname() == net and t.GetClass() == "PCB_VIA"):
            items.append(t)
    return items


def _layers_of(o):
    if o.GetClass() == "PCB_VIA":         # through vias: all four copper layers (In2 links count too)
        return {pcbnew.F_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu, pcbnew.B_Cu}
    if o.GetClass() == "PAD":
        return {lid for lid in (pcbnew.F_Cu, pcbnew.B_Cu) if o.IsOnLayer(lid)}
    return {o.GetLayer()}


def _anchors(o):
    if o.GetClass() == "PCB_TRACK":
        return [o.GetStart(), o.GetEnd()]
    return [o.GetPosition()]


def _hits(o, pt, layer):
    if layer not in _layers_of(o):
        return False
    if o.GetClass() == "PAD":
        return o.HitTest(pt, 0, layer)
    return o.HitTest(pt, 0)


def clusters(board, net):
    items = net_items(board, net)
    parent = list(range(len(items)))

    def f(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]; a = parent[a]
        return a
    for i, o in enumerate(items):
        for pt in _anchors(o):
            for lyr in _layers_of(o):
                for j, q in enumerate(items):
                    if j != i and _hits(q, pt, lyr):
                        parent[f(i)] = f(j)
    groups = defaultdict(list)
    for i, o in enumerate(items):
        groups[f(i)].append(o)
    return [g for g in groups.values() if any(o.GetClass() in ("PAD", "PCB_VIA", "PCB_TRACK") for o in g)]


def item_cells(o, win):
    """(layer, i, j) window cells covered by a board item's copper."""
    i0, j0, i1, j1 = win
    out = []
    bb = o.GetBoundingBox()
    ia, ib = int(math.floor(mm(bb.GetLeft(), 0) / RES)), int(math.ceil(mm(bb.GetRight(), 0) / RES))
    ja, jb = int(math.floor(mm(bb.GetTop(), 1) / RES)), int(math.ceil(mm(bb.GetBottom(), 1) / RES))
    for lid in _layers_of(o):
        l = 0 if lid == pcbnew.F_Cu else 1 if lid == pcbnew.B_Cu else None
        if l is None:
            continue
        for i in range(max(ia, i0), min(ib + 1, i1)):
            for j in range(max(ja, j0), min(jb + 1, j1)):
                if _hits(o, pcbnew.VECTOR2I(nm(i * RES, 0), nm(j * RES, 1)), lid):
                    out.append((l, i - i0, j - j0))
    return out


# ---------------------------------------------------------------------------
# A* with soft obstacles
# ---------------------------------------------------------------------------
def astar(hard, soft_cost, via_ok, starts, goals, goal_any_via=None, max_len=None, budget=4_000_000):
    """hard: [F,B] bool (True = blocked); soft_cost: [F,B] float extra cost; via_ok: bool grid."""
    nx, ny = hard[0].shape
    goal_set = set(goals)
    if goal_set:
        gi = np.array([g[1] for g in goal_set]); gj = np.array([g[2] for g in goal_set])
        gx0, gx1, gy0, gy1 = gi.min(), gi.max(), gj.min(), gj.max()

    def h(i, j):
        if goal_any_via is not None or not goal_set:
            return 0.0
        dx = max(gx0 - i, 0, i - gx1); dy = max(gy0 - j, 0, j - gy1)
        return max(dx, dy) + 0.414 * min(dx, dy)
    openq, best, came, arr = [], {}, {}, {}
    for s in starts:
        best[s] = 0.0; arr[s] = -1
        heapq.heappush(openq, (h(s[1], s[2]), 0.0, s))
    n = 0
    while openq:
        f, g, key = heapq.heappop(openq)
        if g > best.get(key, 1e18) + 1e-9:
            continue
        l, i, j = key
        if (goal_any_via is not None and goal_any_via[i, j]) or key in goal_set:
            path = [key]
            while key in came:
                key = came[key]; path.append(key)
            return path[::-1]
        n += 1
        if n > budget:
            return None
        if max_len is not None and g > max_len:
            continue
        d = arr[key]
        for di, (dx, dy, c) in enumerate(DIRS):
            ni_, nj_ = i + dx, j + dy
            if 0 <= ni_ < nx and 0 <= nj_ < ny and not hard[l][ni_, nj_]:
                ng = g + c + soft_cost[l][ni_, nj_] + (TURN_COST if d not in (-1, di) else 0.0)
                nk = (l, ni_, nj_)
                if ng < best.get(nk, 1e18):
                    best[nk] = ng; came[nk] = key; arr[nk] = di
                    heapq.heappush(openq, (ng + h(ni_, nj_), ng, nk))
        if via_ok[i, j] and not hard[1 - l][i, j]:
            ng = g + VIA_COST + soft_cost[1 - l][i, j]
            nk = (1 - l, i, j)
            if ng < best.get(nk, 1e18):
                best[nk] = ng; came[nk] = key; arr[nk] = -1
                heapq.heappush(openq, (ng + h(i, j), ng, nk))
    return None


# ---------------------------------------------------------------------------
class Router:
    def __init__(self, board):
        self.board = board
        self.geo = Geo(board)
        self.rips = defaultdict(int)

    def window(self, objs, margin):
        if margin is None:
            return FULL
        xs, ys = [], []
        for o in objs:
            bb = o.GetBoundingBox()
            xs += [mm(bb.GetLeft(), 0), mm(bb.GetRight(), 0)]
            ys += [mm(bb.GetTop(), 1), mm(bb.GetBottom(), 1)]
        return (max(0, int((min(xs) - margin) / RES)), max(0, int((min(ys) - margin) / RES)),
                min(NX, int((max(xs) + margin) / RES) + 1), min(NY, int((max(ys) + margin) / RES) + 1))

    def cost_grids(self, net, r, win):
        hard, soft, sF = [], [], []
        per_layer_nets = []
        for L in ("F", "B"):
            h_, s_, byn = self.geo.grids(net, L, r, win)
            c = np.zeros(h_.shape)
            for onet, m in byn.items():
                c[m & ~h_] = np.maximum(c[m & ~h_], SOFT_COST * (1 + self.rips[onet]) ** 2)
            if NO_RIPUP:                       # other nets' routes are hard obstacles: never rip up
                h_ = h_ | (c > 0)
                c[:] = 0
            hard.append(h_); soft.append(c); per_layer_nets.append(byn)
        return hard, soft, per_layer_nets

    def victims(self, path, per_layer_nets):
        v = set()
        for l, i, j in path:
            for onet, m in per_layer_nets[l].items():
                if m[i, j]:
                    v.add(onet)
        return v

    def rip(self, net):
        objs = self.geo.unlocked_of(net)
        if objs:
            self.geo.remove_objs(objs)
        self.rips[net] += 1

    def commit(self, net, path, win, width, end_via=False):
        i0, j0 = win[0], win[1]
        ni = self.board.FindNet(net)
        pts = [(l, (i + i0) * RES, (j + j0) * RES) for l, i, j in path]

        def seg(a, b):
            t = pcbnew.PCB_TRACK(self.board)
            t.SetStart(pcbnew.VECTOR2I(nm(a[1], 0), nm(a[2], 1)))
            t.SetEnd(pcbnew.VECTOR2I(nm(b[1], 0), nm(b[2], 1)))
            t.SetWidth(int(round(width * 1e6)))
            t.SetLayer(pcbnew.F_Cu if a[0] == 0 else pcbnew.B_Cu)
            t.SetNet(ni)
            self.board.Add(t); self.geo.add_track(t)

        def via(x, y):
            v = pcbnew.PCB_VIA(self.board)
            v.SetPosition(pcbnew.VECTOR2I(nm(x, 0), nm(y, 1)))
            v.SetWidth(int(VIA_D * 1e6)); v.SetDrill(int(VIA_DRILL * 1e6))
            v.SetNet(ni)
            self.board.Add(v); self.geo.add_track(v)

        def flush(run):
            if len(run) < 2:
                return
            simp = [run[0]]
            for k in range(1, len(run) - 1):
                a, b, c = simp[-1], run[k], run[k + 1]
                if abs((b[1] - a[1]) * (c[2] - b[2]) - (b[2] - a[2]) * (c[1] - b[1])) > 1e-9:
                    simp.append(b)
            simp.append(run[-1])
            for a, b in zip(simp, simp[1:]):
                seg(a, b)
        run = [pts[0]]
        for p in pts[1:]:
            if p[0] != run[-1][0]:
                flush(run); via(p[1], p[2]); run = [p]
            else:
                run.append(p)
        flush(run)
        if end_via:
            via(pts[-1][1], pts[-1][2])

    # -- one connection ---------------------------------------------------------
    def connect(self, net, ca, cb):
        """Route between two clusters of `net`. Returns set of ripped nets or None on failure."""
        for margin in (5.0, None):
            win = self.window(ca + cb, margin)
            for width in (track_width(net), 0.15, 0.12, 0.1):
                if width > track_width(net):
                    continue
                r = width / 2
                hard, soft, pln = self.cost_grids(net, r, win)
                vok, vnets, _ = self.geo.via_legal(net, win)
                starts = [c for o in ca for c in item_cells(o, win) if not hard[c[0]][c[1], c[2]]]
                goals = [c for o in cb for c in item_cells(o, win) if not hard[c[0]][c[1], c[2]]]
                if not starts or not goals:
                    continue
                path = astar(hard, soft, vok, starts, goals)
                if path:
                    vict = self.victims(path, pln)
                    for k in range(1, len(path)):
                        if path[k][0] != path[k - 1][0]:          # layer change = via here
                            _, vi, vj = path[k]
                            vict |= {n_ for n_, m in vnets.items() if m is not None and m[vi, vj]}
                    vict.discard(net)
                    for vn in vict:
                        self.rip(vn)
                    self.commit(net, path, win, width)
                    return vict
        return None

    def via_stub(self, net, cluster):
        pads = [o for o in cluster if o.GetClass() == "PAD"] or cluster
        for margin in (3.0, 6.0):
            win = self.window(pads, margin)
            for width in (min(track_width(net), 0.25), 0.15, 0.12):
                r = width / 2
                hard, soft, pln = self.cost_grids(net, r, win)
                vok, vnets, vsoft = self.geo.via_legal(net, win)
                starts = [c for o in pads for c in item_cells(o, win) if not hard[c[0]][c[1], c[2]]]
                if not starts:
                    continue
                path = astar(hard, soft, vok, starts, [], goal_any_via=vok, max_len=(margin * 1.5) / RES + 60)
                if path:
                    if len(path) == 1:
                        path = path + path
                    vict = self.victims(path, pln)
                    l, i, j = path[-1]
                    vict |= {k for k, m in vnets.items() if m is not None and m[i, j]}
                    vict.discard(net)
                    for vn in vict:
                        self.rip(vn)
                    self.commit(net, path, win, width, end_via=True)
                    return vict
        return None


def prune(board, geo, drc):
    """Remove unlocked copper with DRC errors, then dead-end stubs and dangling vias."""
    bad = {}
    for v in drc.get("violations", []):
        if v["severity"] == "error":
            for it in v["items"]:
                o = board.GetItem(pcbnew.KIID(it["uuid"]))
                if o is not None:
                    o = o.Cast()
                    if o.GetClass() in ("PCB_TRACK", "PCB_VIA") and not o.IsLocked():
                        bad[o.m_Uuid.AsString()] = o
    if bad:
        geo.remove_objs(list(bad.values()))
    removed = len(bad)
    for _ in range(30):
        dead = []
        for t in list(board.GetTracks()):
            if t.IsLocked() or t.GetLayer() not in (pcbnew.F_Cu, pcbnew.B_Cu) and t.GetClass() != "PCB_VIA":
                continue
            net = t.GetNetname()
            if net == "GND":                    # GND stubs may legitimately end in a pour
                continue
            others = [o for o in net_items(board, net) if o is not t]
            if t.GetClass() == "PCB_VIA":
                touching = sum(1 for o in others if o.GetClass() == "PCB_TRACK" and
                               any(o.HitTest(a, 0) and t.HitTest(a, 0) for a in _anchors(o))) + \
                           sum(1 for o in others if o.GetClass() == "PAD" and
                               any(_hits(o, t.GetPosition(), L) for L in (pcbnew.F_Cu, pcbnew.B_Cu)))
                if touching == 0:
                    dead.append(t)
            else:
                for a in (t.GetStart(), t.GetEnd()):
                    if not any(_hits(o, a, t.GetLayer()) for o in others):
                        dead.append(t)
                        break
        if not dead:
            break
        geo.remove_objs(dead)
        removed += len(dead)
    return removed


def stitch_gnd(board, geo):
    added = 0
    gnd_vias = [t.GetPosition() for t in board.GetTracks() if t.GetClass() == "PCB_VIA" and t.GetNetname() == "GND"]
    gnd_vias += [p.GetPosition() for fp in board.GetFootprints() for p in fp.Pads()
                 if p.GetNetname() == "GND" and p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH]
    for z in board.Zones():
        if z.GetNetname() != "GND" or z.GetLayer() not in (pcbnew.F_Cu, pcbnew.B_Cu) or not z.IsFilled():
            continue
        fill = z.GetFilledPolysList(z.GetLayer())
        for k in range(fill.OutlineCount()):
            island = pcbnew.SHAPE_POLY_SET()
            island.AddOutline(fill.Outline(k))
            if any(island.Contains(v) for v in gnd_vias):
                continue
            bb = fill.Outline(k).BBox()
            win = (max(0, int(mm(bb.GetLeft(), 0) / RES)), max(0, int(mm(bb.GetTop(), 1) / RES)),
                   min(NX, int(mm(bb.GetRight(), 0) / RES) + 1), min(NY, int(mm(bb.GetBottom(), 1) / RES) + 1))
            if win[2] - win[0] < 2 or win[3] - win[1] < 2:
                continue
            vok, _, vsoft = geo.via_legal("GND", win)
            vok = vok & ~vsoft
            cand = np.argwhere(vok)
            if not len(cand):
                continue
            for ci, cj in cand[np.argsort(np.hypot(cand[:, 0] - vok.shape[0] / 2, cand[:, 1] - vok.shape[1] / 2))]:
                x, y = (ci + win[0]) * RES, (cj + win[1]) * RES
                if all(island.Contains(pcbnew.VECTOR2I(nm(x + dx, 0), nm(y + dy, 1)))
                       for dx, dy in ((0, 0), (0.25, 0), (-0.25, 0), (0, 0.25), (0, -0.25))):
                    v = pcbnew.PCB_VIA(board)
                    v.SetPosition(pcbnew.VECTOR2I(nm(x, 0), nm(y, 1)))
                    v.SetWidth(int(VIA_D * 1e6)); v.SetDrill(int(VIA_DRILL * 1e6))
                    v.SetNet(board.FindNet("GND")); v.SetLocked(True)
                    board.Add(v); geo.add_track(v); gnd_vias.append(v.GetPosition())
                    added += 1
                    break
    return added


def has_plane_link(cluster):
    return any(o.GetClass() == "PCB_VIA" or (o.GetClass() == "PAD" and o.GetAttribute() == pcbnew.PAD_ATTRIB_PTH)
               for o in cluster)


def save_fill(board):
    pcbnew.SaveBoard(PCB, board)
    board = pcbnew.LoadBoard(PCB)
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(PCB, board)
    return pcbnew.LoadBoard(PCB)


def main(max_steps=1500):
    with open(DRC, encoding="utf-8") as f:
        drc = json.load(f)
    board = pcbnew.LoadBoard(PCB)
    log(f"pruned {prune(board, Geo(board), drc)} broken/dangling items")
    pcbnew.SaveBoard(PCB, board)
    board = pcbnew.LoadBoard(PCB)              # fresh objects after deletions
    R = Router(board)
    gnd_pads = set()
    for u in drc.get("unconnected_items", []):
        for it in u["items"]:
            if "[GND]" in it["description"] and it["description"].startswith("Pad"):
                gnd_pads.add(it["uuid"])
    nets = sorted({p.GetNetname() for fp in board.GetFootprints() for p in fp.Pads()
                   if p.GetNetname() and not p.GetNetname().startswith("unconnected")})
    queue = [n for n in nets if n not in ("GND",)]
    only = os.environ.get("FR_NETS")              # optional: comma-separated subset of nets to work on
    if only:
        queue = [n for n in queue if n.split("/")[-1] in only.split(",")]
    steps, failed = 0, defaultdict(int)
    stuck = set()                                 # plane clusters whose stub failed: skip, try the others
    while queue and steps < max_steps:
        net = queue.pop(0)
        cl = clusters(board, net)
        if net in VIA_PLANE_NETS:
            def ckey(c):
                return tuple(sorted(o.m_Uuid.AsString() for o in c if o.GetClass() == "PAD"))
            todo = [c for c in cl if not has_plane_link(c) and any(o.GetClass() == "PAD" for o in c)
                    and ckey(c) not in stuck]
            if not todo:
                continue
            steps += 1
            vict = R.via_stub(net, todo[0])
            if vict is None:                  # no room for a via: join plane-linked copper of the same net
                linked = [c for c in cl if has_plane_link(c)]
                if linked:
                    tp = [o.GetPosition() for o in todo[0]]
                    near = min(linked, key=lambda c: min(math.hypot(x.x - y.x, x.y - y.y)
                                                          for x in tp for y in (o.GetPosition() for o in c)))
                    vict = R.connect(net, todo[0], near)
            if vict is None:
                failed[net] += 1
                stuck.add(ckey(todo[0]))
                log(f"  plane stub FAILED {net} at {[o.GetParentFootprint().GetReference() + '.' + o.GetNumber() for o in todo[0] if o.GetClass() == 'PAD']}")
                queue.insert(0, net)          # carry on with this net's other clusters
                continue
        else:
            if net == "VDD":                   # clusters with a via are joined through the VDD plane
                linked = [o for c in cl if has_plane_link(c) for o in c]
                cl = ([linked] if linked else []) + [c for c in cl if not has_plane_link(c)]
            if len(cl) < 2:
                continue
            # nearest pair of clusters
            best = None
            for a in range(len(cl)):
                for b in range(a + 1, len(cl)):
                    pa = [o.GetPosition() for o in cl[a]]; pb = [o.GetPosition() for o in cl[b]]
                    d = min(math.hypot(x.x - y.x, x.y - y.y) for x in pa for y in pb)
                    if best is None or d < best[0]:
                        best = (d, a, b)
            steps += 1
            vict = R.connect(net, cl[best[1]], cl[best[2]])
            if vict is None:
                failed[net] += 1
                log(f"  FAILED {net} ({failed[net]})")
                if failed[net] < 3:
                    queue.append(net)
                continue
        log(f"step {steps}: {net.split('/')[-1]}" + (f"  ripped {sorted(v.split('/')[-1] for v in vict)}" if vict else ""))
        queue.insert(0, net)                  # same net again until it is one piece
        for v in vict:
            if v not in queue and v != "GND":
                queue.append(v)
    # GND pads named in the DRC report (e.g. WLCSP balls) get a stub
    for uid in gnd_pads:
        o = board.GetItem(pcbnew.KIID(uid))
        if o is not None:
            o = o.Cast()
            cl = [c for c in clusters(board, "GND") if o in c or any(x.m_Uuid.AsString() == uid for x in c)]
            if cl and not has_plane_link(cl[0]):
                R.via_stub("GND", cl[0])
    log(f"routing steps: {steps}, unresolved: {dict(failed)}")
    board = save_fill(board)
    geo = Geo(board)
    log(f"GND stitching vias: {stitch_gnd(board, geo)}")
    save_fill(board)


if __name__ == "__main__":
    main(int(os.environ.get("FR_STEPS", "1500")))
