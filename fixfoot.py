import re
import pcbnew

board = pcbnew.GetBoard()
lib_name = "SITMV_Local"
count = 0

for fp in sorted(board.GetFootprints(), key=lambda f: f.GetReference()):
    ref = fp.GetReference().strip()
    val = fp.GetValue().strip() or "PART"
    safe_val = re.sub(r"[^A-Za-z0-9._-]+", "_", val).strip("_")
    fp_name = f"{ref}_{safe_val}"
    fp.SetFPID(pcbnew.LIB_ID(lib_name, fp_name))
    count += 1
    print(f"{ref:6s} -> {lib_name}:{fp_name}")

pcbnew.Refresh()
print(f"\nUpdated {count} footprints. Press Ctrl+S in the PCB Editor to save.")