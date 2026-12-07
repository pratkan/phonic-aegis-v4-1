import os, re, pcbnew

# Adjust if any gap remains (more negative = seats deeper into solder mask)
Z_SEAT_MM = -0.10

board = pcbnew.GetBoard()
board_path = board.GetFileName()
wrl_path = os.path.join(os.path.dirname(board_path), "3dmodels", "TCT40-16.wrl")

# 1. Remove the +0.05 mm undercut gap in the VRML aluminum cylinder
with open(wrl_path, "r", encoding="utf-8") as f:
    wrl = f.read()

wrl = re.sub(
    r"(# Main brushed aluminum cylindrical housing\s+Transform \{\s+translation 0 0 )[0-9.]+(\s+rotation 1 0 0 1\.5707963\s+children \[\s+Shape \{\s+appearance USE MAT_ALU\s+geometry Cylinder \{ radius [0-9.]+ height )[0-9.]+",
    r"\g<1>5.7000\g<2>11.4000",
    wrl,
)

with open(wrl_path, "w", encoding="utf-8") as f:
    f.write(wrl)

# 2. Apply Z_SEAT_MM to every footprint using TCT40-16.wrl
updated = []
for fp in board.GetFootprints():
    for m in fp.Models():
        if "TCT40-16.wrl" in m.m_Filename:
            m.m_Offset = pcbnew.VECTOR3D(m.m_Offset.x, m.m_Offset.y, Z_SEAT_MM)
            updated.append((fp.GetReference(), fp.GetLayerName(), m.m_Offset.x, m.m_Offset.y, m.m_Offset.z))

pcbnew.Refresh()
pcb_thick = pcbnew.ToMM(board.GetDesignSettings().GetBoardThickness())
print(f"Board thickness: {pcb_thick:.2f} mm | Updated {len(updated)} footprints:")
for ref, layer, ox, oy, oz in sorted(updated):
    print(f"  {ref:8s} ({layer}) -> offset=({ox:.2f}, {oy:.2f}, {oz:.2f}) mm")