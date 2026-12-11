#!/bin/sh
# Regenerate the project, then run ERC, export netlist + PDF, and verify the netlist.
set -e
cd "$(dirname "$0")/.."
KC="/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"
python scripts/build_fyp_v1.py
mkdir -p out
"$KC" sch erc --severity-all -o out/erc.rpt FYP_v1.kicad_sch
"$KC" sch export netlist --format kicadsexpr -o out/FYP_v1.net FYP_v1.kicad_sch >/dev/null
"$KC" sch export pdf -o out/FYP_v1.pdf FYP_v1.kicad_sch >/dev/null
python scripts/verify_netlist.py out/FYP_v1.net
python scripts/check_footprints.py out/FYP_v1.net
"$KC" sch export bom --fields 'Reference,Value,Footprint,MPN,Manufacturer,${QUANTITY}' --labels 'Refs,Value,Footprint,MPN,Manufacturer,Qty' --group-by 'Value,Footprint,MPN' --ref-range-delimiter '' --exclude-dnp -o out/FYP_v1_BOM.csv FYP_v1.kicad_sch >/dev/null
echo "BOM: out/FYP_v1_BOM.csv"
