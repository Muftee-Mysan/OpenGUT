"""Escape fan-out for the fine-pitch parts, run on a freshly placed (unrouted) board, BEFORE autorouting.

Every used pad of the fine-pitch footprints gets a short stub to its own via (0.1 mm rule inside their
courtyards, FYP_v1.kicad_dru), so the autorouter later only has to join vias / large pads on any of the
three signal layers (F.Cu, In1.Cu, B.Cu). Existing copper is never moved (no rip-up).

  - ADAU7002 IC3 (0.4 mm WLCSP), BMI270 IC2 (LGA), mics MK1-MK4 (centre pads), nPM1300 IC1 (QFN signal pins)
  - BT40F U1: inner grid pads only (the castellated edge pads are reachable directly)

Run with KiCad's Python:  "C:/Program Files/KiCad/9.0/bin/python.exe" scripts/escape_fanout.py
"""
import os
import sys

os.environ["FR_NO_RIPUP"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pcbnew             # noqa: E402
import finish_route as FR  # noqa: E402

PARTS = ("IC3", "IC2", "MK1", "MK2", "MK3", "MK4", "IC1", "U1")
SKIP_NETS = {"/U_Power_Management/SW1", "/U_Power_Management/SW2"}   # hand-routed buck loops
U1_EDGE = 1.0          # mm: U1 pads closer than this to the module outline count as edge pads


def wanted(board, fp, pad):
    net = pad.GetNetname()
    if not net or net.startswith("unconnected") or net in SKIP_NETS:
        return False
    if fp.GetReference() == "U1":
        bb = fp.GetCourtyard(pcbnew.F_CrtYd).BBox()
        p = pad.GetPosition()
        d = min(p.x - bb.GetLeft(), bb.GetRight() - p.x, p.y - bb.GetTop(), bb.GetBottom() - p.y)
        return pcbnew.ToMM(d) > U1_EDGE
    if fp.GetReference() == "IC1" and pad.GetNumber() == "33":
        return False                       # exposed pad: thermal vias already
    return True


def has_via(cluster):
    return any(o.GetClass() == "PCB_VIA" for o in cluster)


def main():
    board = pcbnew.LoadBoard(FR.PCB)
    board.BuildConnectivity()
    todo = []
    for ref in PARTS:
        fp = board.FindFootprintByReference(ref)
        for pad in fp.Pads():
            if wanted(board, fp, pad):
                todo.append((ref, pad.GetNumber(), pad.GetNetname()))
    done = failed = skipped = 0
    for ref, num, net in todo:
        R = FR.Router(board)
        pad = next(p for p in board.FindFootprintByReference(ref).Pads() if p.GetNumber() == num)
        cl = next((c for c in FR.clusters(board, net)
                   if any(o.m_Uuid.AsString() == pad.m_Uuid.AsString() for o in c)), [pad])
        if has_via(cl):
            skipped += 1
            continue
        if R.via_stub(net, [pad]) is None:
            failed += 1
            print(f"  no escape for {ref}.{num} ({net.split('/')[-1]})")
        else:
            done += 1
        board.BuildConnectivity()
    print(f"escape vias: {done} added, {skipped} already had one, {failed} failed")
    pcbnew.SaveBoard(FR.PCB, board)
    board = pcbnew.LoadBoard(FR.PCB)
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(FR.PCB, board)


if __name__ == "__main__":
    main()
