#!/bin/sh
# Controlled rip-up with rollback for the last unrouted nets.
# For each target net: a short rip-up pass (FR_STEPS small) aimed at that net, then a no-rip-up repair
# pass for whatever it disturbed. The result is kept only if DRC shows fewer unconnected items and
# no errors; otherwise the board is rolled back.
# usage: sh scripts/route_greedy.sh "net1 net2 ..." [rounds]
cd "$(dirname "$0")/.."
PY="/c/Program Files/KiCad/9.0/bin/python.exe"
KC="/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"
NETS="$1"; ROUNDS="${2:-2}"

score() {   # prints "<errors> <unconnected>"
  "$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1
  python -c "
import json; d=json.load(open('out/drc.json',encoding='utf-8'))
print(sum(1 for v in d['violations'] if v['severity']=='error'), len(d['unconnected_items']))"
}

cp FYP_v1.kicad_pcb out/greedy_best.kicad_pcb
set -- $(score); BE=$1; BU=$2
echo "start: errors=$BE unconnected=$BU"
r=1
while [ $r -le "$ROUNDS" ]; do
  for net in $NETS; do
    FR_SOFT=40 FR_STEPS=15 FR_NETS="$net" "$PY" -u scripts/finish_route.py > out/greedy_rip.log 2>&1
    "$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1
    FR_NO_RIPUP=1 FR_STEPS=300 "$PY" -u scripts/finish_route.py > out/greedy_fix.log 2>&1
    set -- $(score); E=$1; U=$2
    if [ "$E" -le "$BE" ] && [ "$U" -lt "$BU" ]; then
      echo "round $r $net: KEEP errors=$E unconnected=$U (was $BU)"
      BE=$E; BU=$U; cp FYP_v1.kicad_pcb out/greedy_best.kicad_pcb
    else
      echo "round $r $net: rollback (got errors=$E unconnected=$U)"
      cp out/greedy_best.kicad_pcb FYP_v1.kicad_pcb
    fi
  done
  r=$((r + 1))
done
cp out/greedy_best.kicad_pcb FYP_v1.kicad_pcb
set -- $(score); echo "final: errors=$1 unconnected=$2"
