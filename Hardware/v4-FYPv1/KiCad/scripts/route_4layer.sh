#!/bin/sh
# 4-layer routing pipeline (2026-12-01): fine-pitch nets first, then Freerouting with In2 for slow nets.
# usage: sh scripts/route_4layer.sh <freerouting.jar> [passes]
set -e
cd "$(dirname "$0")/.."
PY="/c/Program Files/KiCad/9.0/bin/python.exe"
KC="/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"
drc() { "$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1; }
summary() {
  python - <<'PY'
import json, collections, re
d = json.load(open("out/drc.json", encoding="utf-8"))
err = [v for v in d["violations"] if v["severity"] == "error"]
u = d["unconnected_items"]
nets = collections.Counter((re.search(r"\[([^\]]+)\]", x["items"][0]["description"]) or [None, "?"])[1] for x in u)
print(f"  errors={len(err)} unconnected={len(u)} {dict(nets.most_common())}")
PY
}
if [ "$3" = "fromA" ]; then cp out/r4_A.kicad_pcb FYP_v1.kicad_pcb; else
cp FYP_v1.kicad_pcb out/r4_0_placed.kicad_pcb

echo "== A: fine-pitch nets first (0.1 mm rule inside MK/IC2/IC3/U1 courtyards, no rip-up)"
FINE=$("$PY" - <<'PY' 2>/dev/null | tail -1
import pcbnew
b = pcbnew.LoadBoard("FYP_v1.kicad_pcb")
nets = set()
for fp in b.GetFootprints():
    if fp.GetReference() in ("MK1", "MK2", "MK3", "MK4", "IC2", "IC3"):
        nets |= {p.GetNetname().split("/")[-1] for p in fp.Pads() if p.GetNetname() and p.GetNetname() != "GND"
                 and not p.GetNetname().startswith("unconnected")}
nets |= {"3V0", "VDD"}
print(",".join(sorted(nets)))
PY
)
echo "  nets: $FINE"
drc
FR_NO_RIPUP=1 FR_STEPS=400 FR_NETS="$FINE" "$PY" -u scripts/finish_route.py > out/r4_A.log 2>&1
drc; summary; cp FYP_v1.kicad_pcb out/r4_A.kicad_pcb
fi

echo "== B: Freerouting, In2 for the Slow class only, fine-pitch routes locked"
RP_IN2_SIGNAL=1 "$PY" -u scripts/route_pcb.py "$1" "${2:-30}" > out/r4_B.log 2>&1
grep -i "completed with\|unrouted" out/freerouting.log | tail -1 || true
drc; summary; cp FYP_v1.kicad_pcb out/r4_B.kicad_pcb

echo "== C: finisher for leftovers (no rip-up)"
FR_NO_RIPUP=1 FR_STEPS=400 "$PY" -u scripts/finish_route.py > out/r4_C.log 2>&1
drc; summary; cp FYP_v1.kicad_pcb out/r4_C.kicad_pcb

echo "== D: polish (GND stitching, island removal, refill)"
"$PY" scripts/polish_pcb.py 2.0 2>&1 | grep -v "leak\|handler" || true
drc; summary; cp FYP_v1.kicad_pcb out/r4_D.kicad_pcb
"$PY" - <<'PY' 2>&1 | grep -v "leak\|handler"
import pcbnew
b = pcbnew.LoadBoard("FYP_v1.kicad_pcb")
for z in b.Zones():
    if z.IsOnLayer(pcbnew.In2_Cu) and not z.GetIsRuleArea():
        print(f"  In2 {z.GetNetname()}: {z.GetFilledPolysList(pcbnew.In2_Cu).OutlineCount()} filled piece(s)")
n = sum(1 for t in b.GetTracks() if t.GetClass() != "PCB_VIA" and t.GetLayer() == pcbnew.In2_Cu)
print(f"  In2 track segments: {n}")
PY
"$KC" pcb render --side top --width 1400 --height 1400 --quality basic -o out/render_top.png FYP_v1.kicad_pcb >/dev/null 2>&1
"$KC" pcb render --side bottom --width 1400 --height 1400 --quality basic -o out/render_bottom.png FYP_v1.kicad_pcb >/dev/null 2>&1
echo DONE
