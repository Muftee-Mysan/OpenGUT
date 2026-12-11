# Finish FYP_v1 routing: I2C_SDA escape at IC1.13, SCL In2 detour around it, CC1/VBUSOUT clearance, stub cleanup.
import pcbnew, sys
P = sys.argv[1]
b = pcbnew.LoadBoard(P)
MM = pcbnew.FromMM
L = {"F": pcbnew.F_Cu, "B": pcbnew.B_Cu, "In1": pcbnew.In1_Cu, "In2": pcbnew.In2_Cu}
def near(a, x, y, tol=0.006): return abs(pcbnew.ToMM(a.x)-x) < tol and abs(pcbnew.ToMM(a.y)-y) < tol
def seg_is(t, net, layer, p, q):
    return (t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() == net and t.GetLayer() == L[layer] and
            ((near(t.GetStart(), *p) and near(t.GetEnd(), *q)) or (near(t.GetStart(), *q) and near(t.GetEnd(), *p))))
kill_specs = [
    ("CC1", "B", (139.137,108.35), (139.037,108.25)), ("CC1", "B", (139.45,108.35), (139.137,108.35)),
    ("CC1", "B", (139.45,108.35), (139.85,108.35)),   ("CC1", "B", (139.85,108.35), (139.9,108.4)),
    ("CC1", "B", (139.934,108.434), (139.9,108.4)),   ("CC1", "B", (139.934,108.788), (139.934,108.434)),
    ("VBUSOUT", "In1", (140.0,116.013), (138.922,117.091)),
    ("I2C_SCL", "In2", (122.3,118.7), (137.15,103.85)), ("I2C_SCL", "In2", (137.15,103.85), (137.35,103.85)),
]
netname = {"CC1": "/U_Power_Management/CC1", "VBUSOUT": "VBUSOUT", "I2C_SCL": "I2C_SCL"}
kill = []
for n, lay, p, q in kill_specs:
    hits = [t for t in b.GetTracks() if seg_is(t, netname[n], lay, p, q)]
    assert len(hits) >= 1, (n, lay, p, q)
    kill += hits
nets = {n: b.FindNet(n) for n in ("/U_Power_Management/CC1", "I2C_SDA", "I2C_SCL")}
def add(net, layer, pts, w):
    for (x0,y0),(x1,y1) in zip(pts, pts[1:]):
        t = pcbnew.PCB_TRACK(b); t.SetStart(pcbnew.VECTOR2I(MM(x0),MM(y0))); t.SetEnd(pcbnew.VECTOR2I(MM(x1),MM(y1)))
        t.SetWidth(MM(w)); t.SetLayer(L[layer]); t.SetNet(nets[net]); b.Add(t)
def via(net, x, y, d=0.4, dr=0.2):
    v = pcbnew.PCB_VIA(b); v.SetPosition(pcbnew.VECTOR2I(MM(x),MM(y))); v.SetWidth(MM(d)); v.SetDrill(MM(dr))
    v.SetViaType(pcbnew.VIATYPE_THROUGH); v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu); v.SetNet(nets[net]); b.Add(v)
for t in kill: b.Delete(t)
# CC1: drop to y=108.45 so it clears the VBUSOUT jog by >=0.15
add("/U_Power_Management/CC1", "B", [(139.037,108.25),(139.237,108.45),(139.934,108.45),(139.934,108.788)], 0.15)
# I2C_SDA: IC1.13 straight out to a via in the pocket between 3V0 and SCL vias, then In1 to the existing stub
add("I2C_SDA", "B", [(136.85,104.562),(136.85,104.1)], 0.15)
via("I2C_SDA", 136.85, 104.1)
add("I2C_SDA", "In1", [(136.85,104.1),(135.439,106.211)], 0.15)
# I2C_SCL on In2: step SE around the new SDA via, then rejoin the original diagonal
add("I2C_SCL", "In2", [(137.35,103.85),(137.35,104.25),(136.3,105.3),(135.7,105.3),(122.3,118.7)], 0.15)
pcbnew.SaveBoard(P, b)
b = pcbnew.LoadBoard(P); pcbnew.ZONE_FILLER(b).Fill(b.Zones()); pcbnew.SaveBoard(P, b)
print("removed", len(kill), "segments")
