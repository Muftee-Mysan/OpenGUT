#!/bin/sh
# Full re-route, 3 signal layers (F.Cu, In1.Cu with GND pour, B.Cu); In2 = 3V0 plane + VDD island only.
#   0 fresh placement + planes (build_pcb)   1 escape fan-out of the fine-pitch parts first
#   2 Freerouting (escapes locked)           3 no-rip-up finisher   4 polish (stitching, islands, refill)
# usage: sh scripts/route_3sig.sh <freerouting.jar> [passes]
cd "$(dirname "$0")/.."
PY="/c/Program Files/KiCad/9.0/bin/python.exe"
KC="/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"
state() {
  "$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1
  python - <<'PY'
import json, collections, re
d = json.load(open("out/drc.json", encoding="utf-8"))
err = [v for v in d["violations"] if v["severity"] == "error"]
u = d["unconnected_items"]
nets = collections.Counter((re.search(r"\[([^\]]+)\]", x["items"][0]["description"]) or [None, "?"])[1] for x in u)
print(f"  errors={len(err)} unconnected={len(u)} {dict(nets.most_common())}")
PY
}
echo "== 0: fresh placement"
"$PY" -u scripts/build_pcb.py > out/build_pcb.log 2>&1 && tail -1 out/build_pcb.log
state; cp FYP_v1.kicad_pcb out/r3_0.kicad_pcb
echo "== 1: escape fan-out (fine-pitch pins first)"
"$PY" -u scripts/escape_fanout.py 2>&1 | grep -v "leak\|handler"
state; cp FYP_v1.kicad_pcb out/r3_1.kicad_pcb
echo "== 2: Freerouting on F.Cu / In1.Cu / B.Cu (escapes locked)"
RP_IN2_SIGNAL=1 RP_IN1_SIGNAL=1 RP_NO_IN2=1 "$PY" -u scripts/route_pcb.py "$1" "${2:-40}" > out/r3_2.log 2>&1
grep -i "completed with\|completed in" out/freerouting.log | tail -1
state; cp FYP_v1.kicad_pcb out/r3_2.kicad_pcb
echo "== 3: finisher (no rip-up)"
"$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1
FR_NO_RIPUP=1 FR_STEPS=400 "$PY" -u scripts/finish_route.py > out/r3_3.log 2>&1
state; cp FYP_v1.kicad_pcb out/r3_3.kicad_pcb
echo "== 4: polish"
"$PY" scripts/polish_pcb.py 2.0 2>&1 | grep -v "leak\|handler"
state; cp FYP_v1.kicad_pcb out/r3_4.kicad_pcb
"$PY" - <<'PY' 2>&1 | grep -v "leak\|handler"
import pcbnew
b = pcbnew.LoadBoard("FYP_v1.kicad_pcb")
for z in b.Zones():
    if not z.GetIsRuleArea():
        for lid in (pcbnew.In1_Cu, pcbnew.In2_Cu):
            if z.IsOnLayer(lid):
                print(f"  {b.GetLayerName(lid)} {z.GetNetname()}: {z.GetFilledPolysList(lid).OutlineCount()} piece(s)")
for lid in (pcbnew.F_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu, pcbnew.B_Cu):
    n = sum(1 for t in b.GetTracks() if t.GetClass() != "PCB_VIA" and t.GetLayer() == lid)
    print(f"  {b.GetLayerName(lid)} track segments: {n}")
PY
"$KC" pcb render --side top --width 1400 --height 1400 --quality basic -o out/render_top.png FYP_v1.kicad_pcb >/dev/null 2>&1
"$KC" pcb render --side bottom --width 1400 --height 1400 --quality basic -o out/render_bottom.png FYP_v1.kicad_pcb >/dev/null 2>&1
echo DONE
