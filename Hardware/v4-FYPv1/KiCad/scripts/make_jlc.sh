#!/bin/sh
# JLCPCB fab + assembly package for FYP_v1 -> out/jlc/ (gerbers zip, BOM, CPL). Board must be saved with zones filled.
set -e
cd "$(dirname "$0")/.."
KC="/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"; KPY="/c/Program Files/KiCad/9.0/bin/python.exe"
O=out/jlc; rm -rf $O; mkdir -p $O/gerbers
"$KC" pcb export gerbers -o $O/gerbers --layers "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts" --subtract-soldermask --no-x2 FYP_v1.kicad_pcb >/dev/null
"$KC" pcb export drill -o $O/gerbers/ --format excellon --excellon-units mm --excellon-zeros-format decimal --excellon-oval-format alternate --excellon-separate-th --generate-map --map-format gerberx2 FYP_v1.kicad_pcb >/dev/null
"$KC" pcb export pos -o $O/pos_raw.csv --format csv --units mm --side both --exclude-dnp FYP_v1.kicad_pcb >/dev/null
"$KPY" scripts/jlc_bom_cpl.py FYP_v1.kicad_pcb $O/pos_raw.csv $O 2>/dev/null
(cd $O/gerbers && python -c "import zipfile,os;z=zipfile.ZipFile('../FYP_v1_gerbers_JLC.zip','w',zipfile.ZIP_DEFLATED);[z.write(f) for f in sorted(os.listdir('.'))]")
ls $O/gerbers; ls -la $O
