#!/bin/sh
# Last-mile routing: Freerouting may shove/re-route existing signal routes (fine-pitch nets, plane nets and
# the PMIC loops stay locked), then the no-rip-up finisher and the polish pass. The result is kept only if
# DRC has 0 errors, fewer unconnected items than the baseline, and the In2 3V0 / VDD planes are one piece.
# usage: sh scripts/route_finish_unlock.sh <freerouting.jar> <baseline.kicad_pcb> [passes]
cd "$(dirname "$0")/.."
PY="/c/Program Files/KiCad/9.0/bin/python.exe"
KC="/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"
BASE="$2"
FINE="3V0,VDD,ADAU_PDM_CLK,AMB_PDM_CLK,AMB_PDM_DAT,I2C_SCL,I2C_SDA,I2S_BCLK,I2S_LRCK,I2S_SDIN,IMU_INT1,IMU_INT2,PDM_CLK,PDM_DIN"
state() {   # prints: errors unconnected 3V0_pieces VDD_pieces
  "$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1
  E_U=$(python -c "
import json; d=json.load(open('out/drc.json',encoding='utf-8'))
print(sum(1 for v in d['violations'] if v['severity']=='error'), len(d['unconnected_items']))")
  P=$("$PY" -c "
import pcbnew
b=pcbnew.LoadBoard('FYP_v1.kicad_pcb'); c={}
for z in b.Zones():
    if z.IsOnLayer(pcbnew.In2_Cu) and not z.GetIsRuleArea(): c[z.GetNetname()]=z.GetFilledPolysList(pcbnew.In2_Cu).OutlineCount()
print(c.get('3V0',0), c.get('VDD',0))" 2>/dev/null | tail -1)
  echo "$E_U $P"
}
cp "$BASE" FYP_v1.kicad_pcb
set -- "$1" "$BASE" "${3:-40}" $(state); JAR=$1; PASSES=$3; BE=$4; BU=$5
echo "baseline: errors=$BE unconnected=$BU planes(3V0,VDD)=$6,$7"

RP_UNLOCK=1 RP_IN2_SIGNAL=1 RP_LOCK_NETS="$FINE" "$PY" -u scripts/route_pcb.py "$JAR" "$PASSES" > out/rfu_B.log 2>&1
grep -i "completed with\|completed in" out/freerouting.log | tail -1
set -- $(state); echo "after Freerouting: errors=$1 unconnected=$2 planes=$3,$4"
"$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1
FR_NO_RIPUP=1 FR_STEPS=400 "$PY" -u scripts/finish_route.py > out/rfu_C.log 2>&1
set -- $(state); echo "after finisher: errors=$1 unconnected=$2 planes=$3,$4"
"$PY" scripts/polish_pcb.py 2.0 2>&1 | grep -v "leak\|handler"
set -- $(state); E=$1; U=$2; P3=$3; PV=$4
echo "after polish: errors=$E unconnected=$U planes=$P3,$PV"
if [ "$E" -eq 0 ] && [ "$U" -lt "$BU" ] && [ "$P3" -eq 1 ] && [ "$PV" -eq 1 ]; then
  echo "KEEP"; cp FYP_v1.kicad_pcb out/rfu_best.kicad_pcb
else
  echo "ROLLBACK to baseline"; cp FYP_v1.kicad_pcb out/rfu_rejected.kicad_pcb; cp "$BASE" FYP_v1.kicad_pcb
fi
"$KC" pcb drc --severity-all --schematic-parity --format json -o out/drc.json FYP_v1.kicad_pcb >/dev/null 2>&1
echo DONE
