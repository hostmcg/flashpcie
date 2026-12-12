"""Build flash-card.kicad_pcb from placement.json (run placement.py first).

Each placed block becomes a courtyard rectangle with its reference and label
on the matching side (F.CrtYd/F.Fab or B.CrtYd/B.Fab). Keepouts go on
Dwgs.User. These are placement blocks, not footprints: real footprints replace
them as vendor drawings arrive (K1).
"""
import json
import pcbnew

MM = pcbnew.FromMM
P = json.load(open("placement.json"))
L, W = P["board"]["L"], P["board"]["W"]
b = pcbnew.BOARD()


def rect(layer, x, y, w, h, width=0.12):
    pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    for a, c in zip(pts, pts[1:]):
        s = pcbnew.PCB_SHAPE(b)
        s.SetShape(pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(pcbnew.VECTOR2I(MM(a[0]), MM(a[1])))
        s.SetEnd(pcbnew.VECTOR2I(MM(c[0]), MM(c[1])))
        s.SetLayer(layer)
        s.SetWidth(MM(width))
        b.Add(s)


def text(layer, x, y, t, size, mirror=False):
    tx = pcbnew.PCB_TEXT(b)
    tx.SetText(t)
    tx.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    tx.SetLayer(layer)
    tx.SetTextSize(pcbnew.VECTOR2I(MM(size), MM(size)))
    tx.SetMirrored(mirror)
    b.Add(tx)


rect(pcbnew.Edge_Cuts, 0, 0, L, W, 0.1)
x0, sw = P["board"]["slice_x0"], P["board"]["slice_w"]
for s in range(4):
    rect(pcbnew.Cmts_User, x0 + s * sw, 0, sw, W - 9, 0.08)
    text(pcbnew.Cmts_User, x0 + s * sw + sw / 2, W - 12, f"Slice {s}", 2.0)

for it in P["items"]:
    x, y, w, h = it["x"], it["y"], it["w"], it["h"]
    size = max(0.6, min(1.4, w / max(6, len(it["ref"]) * 1.2)))
    if it["kind"] == "keepout":
        rect(pcbnew.Dwgs_User, x, y, w, h)
        text(pcbnew.Dwgs_User, x + w / 2, y + h / 2, it["label"], 1.0)
        continue
    top = it["side"] == "top"
    crt = pcbnew.F_CrtYd if top else pcbnew.B_CrtYd
    fab = pcbnew.F_Fab if top else pcbnew.B_Fab
    rect(crt, x, y, w, h)
    text(fab, x + w / 2, y + h / 2, it["ref"], size, mirror=not top)

pcbnew.SaveBoard("flash-card.kicad_pcb", b)
print("saved", len(P["items"]), "blocks")
