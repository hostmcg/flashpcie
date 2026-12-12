"""K1: create the flash-card KiCad 7 board with outline and floorplan zones.
Run: python3 make_board.py  (writes flash-card.kicad_pcb)"""
import pcbnew
MM = pcbnew.FromMM
b = pcbnew.BOARD()
L, W = 312.0, 111.15   # CEM full-height full-length (approx; exact outline from CEM drawing)

def rect(layer, x0, y0, x1, y1, width=0.15):
    for (a, c) in [((x0,y0),(x1,y0)),((x1,y0),(x1,y1)),((x1,y1),(x0,y1)),((x0,y1),(x0,y0))]:
        s = pcbnew.PCB_SHAPE(b); s.SetShape(pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(pcbnew.VECTOR2I(MM(a[0]),MM(a[1]))); s.SetEnd(pcbnew.VECTOR2I(MM(c[0]),MM(c[1])))
        s.SetLayer(layer); s.SetWidth(MM(width)); b.Add(s)

def text(layer, x, y, t, size=2.0):
    tx = pcbnew.PCB_TEXT(b); tx.SetText(t); tx.SetPosition(pcbnew.VECTOR2I(MM(x),MM(y)))
    tx.SetLayer(layer); tx.SetTextSize(pcbnew.VECTOR2I(MM(size),MM(size))); b.Add(tx)

# Board outline (y=0 top edge, y=W bottom edge with gold fingers; x=0 bracket end)
rect(pcbnew.Edge_Cuts, 0, 0, L, W, 0.1)
D, U = pcbnew.Dwgs_User, pcbnew.Cmts_User
# Gold fingers (x16), placeholder position; exact per CEM drawing
rect(D, 41, W-8, 130, W); text(U, 85, W-4, "PCIe x16 gold fingers (placeholder, use CEM drawing)", 1.5)
# Keepouts and zones
rect(D, 0, 0, 15, W); text(U, 7.5, W/2, "Bracket keepout", 1.5)
rect(D, 15, 0, 55, W-9); text(U, 35, 10, "Switch PEX89048", 2); text(U, 35, 16, "+ clocks, MCU, debug", 1.5)
zones = [(55,119,"Slice 0"),(119,183,"Slice 1"),(183,247,"Slice 2"),(247,311,"Slice 3")]
for x0,x1,name in zones:
    rect(D, x0, 0, x1, W-9)
    cx=(x0+x1)/2
    text(U, cx, W-15, name, 2.5)
    rect(D, cx-16, 30, cx+16, 62); text(U, cx, 46, "Agilex 5 (B32A)", 1.5)
    rect(D, cx-28, 66, cx+28, 80); text(U, cx, 73, "5x DDR5", 1.5)
    rect(D, x0+2, 14, x0+20, 28); text(U, x0+11, 21, "Core VRM", 1.2)
    text(U, cx, 87, "12x NAND on bottom side", 1.5)
rect(D, 255, 0, 300, 10); text(U, 277, 5, "12V-2x6 aux (top edge)", 1.2)
text(U, 150, 5, "Airflow: tail -> bracket", 1.8)
b.SetFileName("flash-card.kicad_pcb")
pcbnew.SaveBoard("flash-card.kicad_pcb", b)
print("ok")
