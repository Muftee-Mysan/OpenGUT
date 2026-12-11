#!/bin/sh
# DRC + top/bottom renders of FYP_v1.kicad_pcb into out/
cd "$(dirname "$0")/.."
KC="/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"
"$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null
"$KC" pcb export svg --layers "F.Cu,F.Courtyard,F.Fab,F.Silkscreen,Edge.Cuts" --page-size-mode 2 --exclude-drawing-sheet -o out/pcb_top.svg FYP_v1.kicad_pcb >/dev/null
"$KC" pcb export svg --layers "B.Cu,B.Courtyard,B.Fab,B.Silkscreen,Edge.Cuts" --mirror --page-size-mode 2 --exclude-drawing-sheet -o out/pcb_bottom.svg FYP_v1.kicad_pcb >/dev/null
python - <<'PY'
import json, collections
d = json.load(open("out/drc.json", encoding="utf-8"))
c = collections.Counter((v["severity"], v["type"]) for v in d["violations"])
for (sev, t), n in sorted(c.items()):
    print(f"{sev:8s} {t:32s} {n}")
print("unconnected items:", len(d.get("unconnected_items", [])))
print("schematic parity:", len(d.get("schematic_parity", [])))
PY
