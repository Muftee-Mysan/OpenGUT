"""JLCPCB assembly BOM + CPL from FYP_v1.kicad_pcb (run with KiCad's python).
BOM groups by (value, footprint, LCSC). CPL comes from kicad-cli's position file (all footprints not
excluded from position files, so U1 with attribute 'other' is kept) reformatted to JLC column names."""
import pcbnew, csv, sys, collections, os
pcb, posfile, outdir = sys.argv[1:4]
b = pcbnew.LoadBoard(pcb)
groups = collections.OrderedDict(); missing = []
for f in sorted(b.GetFootprints(), key=lambda f: (f.GetReference()[0], int(''.join(c for c in f.GetReference() if c.isdigit()) or 0))):
    a = f.GetAttributes()
    if a & pcbnew.FP_EXCLUDE_FROM_BOM or a & pcbnew.FP_BOARD_ONLY or f.IsDNP(): continue
    lc = f.GetFieldText("LCSC") if f.HasFieldByName("LCSC") else ""
    if not lc: missing.append(f.GetReference())
    key = (f.GetValue(), f.GetFPIDAsString().split(":")[-1], lc)
    groups.setdefault(key, []).append(f.GetReference())
with open(os.path.join(outdir, "FYP_v1_BOM_JLC.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh, quoting=csv.QUOTE_ALL); w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
    for (val, fp, lc), refs in groups.items(): w.writerow([val, ",".join(refs), fp, lc])
bom_refs = {r for refs in groups.values() for r in refs}
rows = list(csv.DictReader(open(posfile, encoding="utf-8")))
with open(os.path.join(outdir, "FYP_v1_CPL_JLC.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh, quoting=csv.QUOTE_ALL); w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
    for r in rows:
        if r["Ref"] not in bom_refs: continue
        w.writerow([r["Ref"], r["PosX"] + "mm", r["PosY"] + "mm", "Top" if r["Side"].lower() == "top" else "Bottom", r["Rot"]])
cpl_refs = {r["Ref"] for r in rows}
print("BOM lines", len(groups), "parts", len(bom_refs), "| CPL rows", len(bom_refs & cpl_refs))
print("missing LCSC:", missing or "none", "| in BOM but not in CPL:", sorted(bom_refs - cpl_refs) or "none")
