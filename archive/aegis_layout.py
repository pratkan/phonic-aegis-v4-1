import pcbnew

board = pcbnew.GetBoard()
def mm(val): return int(round(val * 1e6))

# 1. Remove existing Edge.Cuts and Zones so re-running never duplicates geometry
for item in list(board.GetDrawings()):
    if item.GetLayer() == pcbnew.Edge_Cuts:
        board.Remove(item)
for zone in list(board.Zones()):
    board.Remove(zone)

# 2. Create clean 100 x 100 mm Board Outline anchored at (0, 0)
for p1, p2 in [((0, 0), (100, 0)), ((100, 0), (100, 100)), ((100, 100), (0, 100)), ((0, 100), (0, 0))]:
    seg = pcbnew.PCB_SHAPE(board)
    seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
    seg.SetLayer(pcbnew.Edge_Cuts)
    seg.SetWidth(mm(0.15))
    seg.SetStart(pcbnew.VECTOR2I(mm(p1[0]), mm(p1[1])))
    seg.SetEnd(pcbnew.VECTOR2I(mm(p2[0]), mm(p2[1])))
    board.Add(seg)

# 3. Place 32x TCT40-16T Transducers (8x4 Grid, rotated 90 deg so pins are vertical)
# 12.0 mm X-pitch across X=[8.0..92.0] and 12.2 mm Y-pitch across Y=[8.5..45.1]
# Vertical pin span is +-5.0 mm (10.0 mm), leaving 2.2 mm clearance between vertical rows
cols, rows = 8, 4
x_start, x_step = 8.0, 12.0
y_start, y_step = 8.5, 12.2
for idx in range(32):
    r = idx // cols
    c = idx % cols
    fp = board.FindFootprintByReference(f"TCT{idx+1}")
    if fp:
        fp.SetPosition(pcbnew.VECTOR2I(mm(x_start + c * x_step), mm(y_start + r * y_step)))
        fp.SetOrientationDegrees(90)

# 4. Place 8x Resonant Tank Passives (Y = 53.0 .. 60.0 mm, well clear of TCT row 4 at Y=45.1)
for ch in range(8):
    cx = 7.5 + ch * 12.1
    for ref, oy, rot in [
        (f"L_RES{ch}", 53.5, 0),
        (f"R_DMP{ch}", 58.0, 90),
        (f"C_BLK{ch}", 61.5, 0),
    ]:
        fp = board.FindFootprintByReference(ref)
        if fp:
            fp.SetPosition(pcbnew.VECTOR2I(mm(cx), mm(oy)))
            fp.SetOrientationDegrees(rot)

# 5. Place 4x TC4427 Drivers & Gate Resistors (Y = 66.5 .. 71.5 mm)
for d in range(4):
    dx = 13.5 + d * 24.2
    for ref, ox, oy, rot in [
        (f"U_DRV{d+1}",  0.0,  68.5, 90),
        (f"CB_DRV{d+1}", -6.5, 66.5, 0),
        (f"CH_DRV{d+1}", -6.5, 70.0, 0),
        (f"R_PWM{d*2}",   6.5, 66.5, 0),
        (f"R_PWM{d*2+1}", 6.5, 70.0, 0),
    ]:
        fp = board.FindFootprintByReference(ref)
        if fp:
            fp.SetPosition(pcbnew.VECTOR2I(mm(dx + ox), mm(oy)))
            fp.SetOrientationDegrees(rot)

# 6. Lower Control, Power & Isolated AFE Zone (Y = 76.0 .. 97.5 mm, inside 100 mm edge)
placements = {
    # Power Entry & Buck (Bottom Left)
    "J_PWR":       (6.5,  88.0, 90),
    "U_BUCK":      (18.5, 86.0, 0),
    "CB_PWR12":    (13.0, 80.0, 0),
    "CH_PWR12":    (13.0, 83.5, 0),
    "CB_PWR5":     (24.0, 80.0, 0),
    "CH_PWR5":     (24.0, 83.5, 0),

    # ESP32-S3-DevKitC-1 Headers (22 pins x 2.54 mm = 53.34 mm -> orient horizontally along bottom)
    "J_MCU_L":     (22.0, 97.0, 90),
    "J_MCU_R":     (22.0, 76.0, 90),
    "CB_MCU33":    (31.0, 80.0, 0),
    "CH_MCU33":    (31.0, 83.5, 0),

    # BME680 & I2C / I2S Damping (Center-Right)
    "U_BME680":    (79.0, 77.0, 90),
    "R_PU1":       (79.0, 81.5, 0),
    "R_PU2":       (83.5, 81.5, 0),
    "R_MCLK":      (79.0, 85.0, 0),
    "R_BCLK":      (79.0, 88.0, 0),
    "R_LRCK":      (79.0, 91.0, 0),

    # Analog Front-End & Codecs (Far Right - Isolated from HV)
    "J_PIEZO":     (96.5, 78.0, 180),
    "U_AFE":       (90.5, 83.0, 0),
    "CB_AFE":      (86.0, 77.5, 0),
    "CH_AFE":      (90.5, 77.5, 0),
    "R_B1":        (85.5, 81.5, 0),
    "R_B2":        (85.5, 84.5, 0),
    "C_HP1":       (95.5, 85.5, 0),
    "C_HP2":       (95.5, 88.5, 0),
    "R_IN1":       (90.5, 88.5, 0),
    "R_IN2":       (90.5, 91.5, 0),
    "R_FB1":       (85.5, 88.5, 0),
    "R_FB2":       (85.5, 91.5, 0),

    "U_PCM1808":   (68.0, 96.5, 90),
    "J_AMB_MIC":   (96.5, 93.0, 180),
    "U_MAX98357A": (91.5, 97.0, 90),
}

for ref, (x, y, rot) in placements.items():
    fp = board.FindFootprintByReference(ref)
    if fp:
        fp.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
        fp.SetOrientationDegrees(rot)

# 7. Solid B.Cu GND Plane Pour
gnd_net = board.FindNet("GND")
if gnd_net:
    gnd_zone = pcbnew.ZONE(board)
    gnd_zone.SetNet(gnd_net)
    gnd_zone.SetLayer(pcbnew.B_Cu)
    gnd_zone.SetMinThickness(mm(0.25))
    gnd_zone.SetThermalReliefGap(mm(0.3))
    gnd_zone.SetThermalReliefSpokeWidth(mm(0.4))
    z_poly = gnd_zone.Outline()
    z_poly.NewOutline()
    for zx, zy in [(0.5, 0.5), (99.5, 0.5), (99.5, 99.5), (0.5, 99.5)]:
        z_poly.Append(mm(zx), mm(zy))
    board.Add(gnd_zone)

pcbnew.Refresh()
print("UPDATED LAYOUT COMPLETE: Press 'B' to fill zones, then re-run DRC.")
