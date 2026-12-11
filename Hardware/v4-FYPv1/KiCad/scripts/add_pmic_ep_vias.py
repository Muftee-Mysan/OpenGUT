import pcbnew, sys
P=sys.argv[1]; b=pcbnew.LoadBoard(P); MM=pcbnew.FromMM; g=b.FindNet("GND")
for x,y in [(136.6,105.9),(137.5,105.9),(135.9,108.15),(136.6,108.15),(137.5,108.15)]:
    v=pcbnew.PCB_VIA(b); v.SetPosition(pcbnew.VECTOR2I(MM(x),MM(y))); v.SetWidth(MM(0.4)); v.SetDrill(MM(0.2))
    v.SetViaType(pcbnew.VIATYPE_THROUGH); v.SetLayerPair(pcbnew.F_Cu,pcbnew.B_Cu); v.SetNet(g); b.Add(v)
pcbnew.SaveBoard(P,b); b=pcbnew.LoadBoard(P); pcbnew.ZONE_FILLER(b).Fill(b.Zones()); pcbnew.SaveBoard(P,b)
