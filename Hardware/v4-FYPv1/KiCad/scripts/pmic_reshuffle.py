"""Local escape re-shuffle at the nPM1300 (IC1): the first escape pass took pins in number order, so pins
13/16 (top row) and 22/24 (right side) used the only exits of pins 14, 15 and 23. Clear the neighbours'
unlocked copper in a small window round IC1, escape the boxed-in pins FIRST, then the neighbours again.
The finisher (no rip-up) then reconnects the affected nets. Run with KiCad's Python.
"""
import os
import sys

os.environ["FR_NO_RIPUP"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pcbnew             # noqa: E402
import finish_route as FR  # noqa: E402

FIRST = ["14", "15", "23"]                 # boxed-in pins (I2C_SCL, SHPHLD, CC1)
NEIGH = ["13", "16", "22", "24"]           # their neighbours (I2C_SDA, PMIC_VSET2, VBUSOUT, CC2)
WIN = (35.6, 1.2, 41.6, 10.2)              # board mm round IC1 (bottom side)


def inside(p):
    x, y = pcbnew.ToMM(p.x) - FR.ORG[0], pcbnew.ToMM(p.y) - FR.ORG[1]
    return WIN[0] <= x <= WIN[2] and WIN[1] <= y <= WIN[3]


def main():
    board = pcbnew.LoadBoard(FR.PCB)
    ic = board.FindFootprintByReference("IC1")
    pads = {p.GetNumber(): p for p in ic.Pads()}
    nets = {pads[n].GetNetname() for n in NEIGH}
    kill = []
    for t in board.GetTracks():
        if t.IsLocked() or t.GetNetname() not in nets:
            continue
        pts = [t.GetPosition()] if t.GetClass() == "PCB_VIA" else [t.GetStart(), t.GetEnd()]
        if any(inside(p) for p in pts):
            kill.append(t)
    for t in kill:
        board.Delete(t)
    print(f"cleared {len(kill)} neighbour segments/vias round IC1 ({sorted(n.split('/')[-1] for n in nets)})")
    board.BuildConnectivity()
    for num in FIRST + NEIGH:
        R = FR.Router(board)
        pad = next(p for p in board.FindFootprintByReference("IC1").Pads() if p.GetNumber() == num)
        net = pad.GetNetname()
        cl = next((c for c in FR.clusters(board, net)
                   if any(o.m_Uuid.AsString() == pad.m_Uuid.AsString() for o in c)), [pad])
        if any(o.GetClass() == "PCB_VIA" for o in cl):
            print(f"  IC1.{num}: already has a via")
            continue
        ok = R.via_stub(net, [pad]) is not None
        print(f"  IC1.{num} ({net.split('/')[-1]}): {'escaped' if ok else 'NO ROOM'}")
        board.BuildConnectivity()
    pcbnew.SaveBoard(FR.PCB, board)


if __name__ == "__main__":
    main()
