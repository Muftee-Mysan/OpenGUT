#!/bin/sh
# Full routing pipeline: build placement -> autoroute (Freerouting) -> finishing router -> DRC
# usage: sh scripts/route_all.sh <freerouting.jar> [passes]
set -e
cd "$(dirname "$0")/.."
PY="/c/Program Files/KiCad/9.0/bin/python.exe"
"$PY" -u scripts/build_pcb.py > out/build_pcb.log 2>&1
"$PY" -u scripts/route_pcb.py "$1" "${2:-20}" > out/route.log 2>&1
sh scripts/pcb_check.sh > out/drc_after_autoroute.txt
cp FYP_v1.kicad_pcb out/FYP_v1_autorouted.kicad_pcb
"$PY" -u scripts/finish_route.py > out/finish.log 2>&1
sh scripts/pcb_check.sh
