#!/bin/sh
# Last connections through an inner layer, one net at a time with rollback: In2 first, then In1.
# Kept only if DRC errors stay 0, unconnected drops, and GND (In1) / 3V0 / VDD (In2) are each one piece.
# usage: sh scripts/route_inner_last.sh "NET1 NET2 ..."
cd "$(dirname "$0")/.."
PY="/c/Program Files/KiCad/9.0/bin/python.exe"
KC="/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"
state() {   # errors unconnected gnd_in1 3v0_in2 vdd_in2
  "$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1
  E_U=$(python -c "
import json; d=json.load(open('out/drc.json',encoding='utf-8'))
print(sum(1 for v in d['violations'] if v['severity']=='error'), len(d['unconnected_items']))")
  P=$("$PY" -c "
import pcbnew
b=pcbnew.LoadBoard('FYP_v1.kicad_pcb'); c={}
for z in b.Zones():
    if z.GetIsRuleArea(): continue
    for lid,tag in ((pcbnew.In1_Cu,'1'),(pcbnew.In2_Cu,'2')):
        if z.IsOnLayer(lid): c[z.GetNetname()+tag]=c.get(z.GetNetname()+tag,0)+z.GetFilledPolysList(lid).OutlineCount()
print(c.get('GND1',0), c.get('3V02',0), c.get('VDD2',0))" 2>/dev/null | tail -1)
  echo "$E_U $P"
}
NETS="$1"
cp FYP_v1.kicad_pcb out/inner_best.kicad_pcb
set -- $(state); BE=$1; BU=$2
echo "start: errors=$BE unconnected=$BU planes(GND-In1,3V0,VDD)=$3,$4,$5"
for net in $NETS; do
  for layer in ${RL_LAYERS:-In2 In1}; do
    RL_LAYER=$layer "$PY" -u scripts/in2_route.py "$net" 2>&1 | grep -v "leak\|handler" | sed "s/^/   /"
    set -- $(state); E=$1; U=$2
    if [ "$E" -eq 0 ] && [ "$U" -lt "$BU" ] && [ "$4" -eq 1 ] && [ "$5" -eq 1 ]; then
      echo "$net via $layer: KEEP unconnected=$U (was $BU)"
      BU=$U; cp FYP_v1.kicad_pcb out/inner_best.kicad_pcb
      break
    else
      echo "$net via $layer: rollback (errors=$E unconnected=$U planes=$3,$4,$5)"
      cp out/inner_best.kicad_pcb FYP_v1.kicad_pcb
    fi
  done
done
cp out/inner_best.kicad_pcb FYP_v1.kicad_pcb
set -- $(state); echo "final: errors=$1 unconnected=$2 planes(GND-In1,3V0,VDD)=$3,$4,$5"
