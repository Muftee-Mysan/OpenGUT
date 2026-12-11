"""Print courtyard and pad extents of footprints (parsed directly from .kicad_mod)."""
import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kicadgen as k
SH = os.path.join(k.KICAD_SHARE, "footprints")
PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def fp_path(fpid):
    lib, name = fpid.split(":", 1)
    d = os.path.join(PROJ, "FYP_v1.pretty") if lib == "FYP_v1" else os.path.join(SH, lib + ".pretty")
    return os.path.join(d, name + ".kicad_mod")

def extents(fpid):
    with open(fp_path(fpid), encoding="utf-8") as f:
        fp = k.parse_sexpr(f.read())[0]
    cy, pads = [], []
    for g in fp:
        if not isinstance(g, list) or not g:
            continue
        lay = k.find(g, "layer")
        if g[0] in ("fp_line", "fp_rect", "fp_arc", "fp_circle", "fp_poly") and lay and str(lay[1]) == "F.CrtYd":
            for key in ("start", "end", "mid", "center"):
                n = k.find(g, key)
                if n: cy.append((float(n[1]), float(n[2])))
            pts = k.find(g, "pts")
            if pts: cy += [(float(p[1]), float(p[2])) for p in pts[1:]]
        if g[0] == "pad":
            at, size = k.find(g, "at"), k.find(g, "size")
            x, y = float(at[1]), float(at[2]); rot = float(at[3]) if len(at) > 3 else 0
            w, h = float(size[1]), float(size[2])
            if rot % 180: w, h = h, w
            pads.append((str(g[1]), x - w/2, y - h/2, x + w/2, y + h/2))
    bb = lambda pts: (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
    return (bb(cy) if cy else None), (bb([(p[1], p[2]) for p in pads] + [(p[3], p[4]) for p in pads]) if pads else None), pads

if __name__ == "__main__":
    for fid in sys.argv[1:]:
        cy, pb, _ = extents(fid)
        f = lambda b: "(%.2f,%.2f)-(%.2f,%.2f) %.2fx%.2f" % (b[0], b[1], b[2], b[3], b[2]-b[0], b[3]-b[1]) if b else "-"
        print(f"{fid}\n   courtyard {f(cy)}\n   pads      {f(pb)}")
