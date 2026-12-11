"""Check every component's footprint exists and its pads cover the symbol's pins.

usage: python scripts/check_footprints.py out/FYP_v1.net
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kicadgen as k  # noqa: E402

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOCK = os.path.join(k.KICAD_SHARE, "footprints")


def pads(fp_id):
    lib, name = fp_id.split(":", 1)
    folder = os.path.join(PROJ, "FYP_v1.pretty") if lib == "FYP_v1" else os.path.join(STOCK, lib + ".pretty")
    path = os.path.join(folder, name + ".kicad_mod")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return {p for p in re.findall(r'\(pad "([^"]*)"', f.read()) if p}


def main(netfile):
    with open(netfile, encoding="utf-8") as f:
        root = k.parse_sexpr(f.read())[0]
    pins = {}
    for net in k.find_all(k.find(root, "nets"), "net"):
        for node in k.find_all(net, "node"):
            pins.setdefault(str(k.find(node, "ref")[1]), set()).add(str(k.find(node, "pin")[1]))
    bad = 0
    for comp in k.find_all(k.find(root, "components"), "comp"):
        ref = str(k.find(comp, "ref")[1])
        fpn = k.find(comp, "footprint")
        fp = str(fpn[1]) if fpn else ""
        if not fp:
            print(f"{ref}: no footprint")
            bad += 1
            continue
        pset = pads(fp)
        if pset is None:
            print(f"{ref}: footprint {fp} not found")
            bad += 1
            continue
        sym = pins.get(ref, set())
        if sym - pset or pset - sym:
            print(f"{ref} ({fp}): pins without pad {sorted(sym - pset)}, pads without pin {sorted(pset - sym)}")
            bad += 1
    print(f"footprint check: {len(k.find_all(k.find(root, 'components'), 'comp'))} components, {bad} problems")
    return bad


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1]) else 0)
