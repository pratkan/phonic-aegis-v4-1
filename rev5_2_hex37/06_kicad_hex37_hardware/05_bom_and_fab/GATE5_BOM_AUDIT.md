# Step 5 — Gate 5 Production BOM, CPL & India Landed Cost Audit

## 1. Netlist-to-BOM Reconciliation
- **Board A (`hex37_emitter.xml`):** `217` parts mapped (`178` SMT PCBA placements in `board_a_jlcpcb_cpl.csv` + `39` THT/mezzanine hand-solder parts)
- **Board B (`hex37_carrier.xml`):** `73` parts mapped (`68` SMT PCBA placements in `board_b_jlcpcb_cpl.csv` + `5` THT/plug-in parts)
- **Unmapped / Blank MPN Lines:** **`0`** (100% of 290 electrical parts resolved)

## 2. Prototype Cost Breakdown (1-Unit Build, `@ ₹85/USD`)
| Subsystem / Bucket | Cost (USD) | Cost (INR) | Sourcing Channel |
| :--- | ---: | ---: | :--- |
| **SMT PCBA Components (Board A + B, `TC4427AEOA713` SOIC-8 `C20551`)** | `$49.28` | `₹4,189` | LCSC / JLCPCB PCBA |
| **THT Transducers & Mezzanine (`37× MA40S4S` + Headers)** | `$86.20` | `₹7,327` | Mouser / India Dist. |
| **Plug-In FPGA SOM (`Colorlight i9 v7.2` + 200P SODIMM)** | `$58.00` | `₹4,930` | India Online (`~₹4,929`) |
| **2× 90 mm 4-Layer Bare PCBs + Mechanical Standoffs/Piezos** | `$32.00` | `₹2,720` | JLCPCB / Local |
| **Total (Production SOIC-8 `TC4427AEOA713` Active BOM)** | **`$225.48`** | **`₹19,166`** | **All Verified** |
| *Reference Only: Legacy MSOP-8 `TC4427AEUA713` Baseline* | *`$292.45`* | *`₹24,858`* | *Saves `₹5,692` via SOIC-8* |

## 3. Production Fabrication & JLCPCB PCBA Checklist
1. **4-Layer Copper Routing Complete:** Both `hex37_emitter.kicad_pcb` (`3,834` tracks, `394` vias) and `hex37_carrier.kicad_pcb` (`2,107` tracks, `350` vias, `+12V_ARRAY`/`+5V_DIG` widened up to `1.00 mm`) pass strict KiCad 9.0 DRC (`0` violations, `0` unconnected).
2. **Board B Discrete Expansion Complete:** `U1` (`CH221K`), `U4` (`BME680` LGA-8), `U5` (`TPS3808G01`), `U9` (`TPS54302DDCR`), `U10` (`AMS1117-3.3`), `U11` (`AP2112K-3.3`), `U12` (`SN74LVC1G08`), `U13` (`SN74LVC1G04`), `D1`/`D2` (`SS34`), and `D3` (`SMBJ15A`) are all real discrete footprints (`73` parts total).
3. **PCBA Side-Split & 3D Rotation Check:**
   - **Board A (`178` SMT):** `168` Bottom + `10` Top (`C101`–`C110`, `1206` bulk caps). Optional cost saver: untick `C101`–`C110` at JLCPCB PCBA checkout and hand-solder them to qualify Board A for single-sided Economic PCBA.
   - **Board B (`68` SMT):** `66` Top + `2` Bottom (`J3` USB-C 16P, `J6` JST-GH-4P).
   - Verify Pin-1 / cathode orientation in JLCPCB's 3D PCBA preview for all ICs, diodes (`D1`–`D3`), `470uF` cap, `ESP32-S3`, `BME680`, and connectors (`J3`, `J6`) before placing the order.

- **Gate 5 Verdict:** **`PASS`** (all 290 parts mapped, zero blank MPNs, production JLCPCB BOM+CPL synchronized)
