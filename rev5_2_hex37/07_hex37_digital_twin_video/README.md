# Phonic Aegis v5.2-Hex37 — Physics-Grounded 3D Digital Twin

End-to-end CAD, SPICE, 3D nonlinear acoustic, and raytraced Cycles OptiX verification package for the **Phonic Aegis v5.2-Hex37** 40 kHz phased ultrasonic array.

## Primary Deliverables (`05_final_video/`)
| File | Format | Duration | Size | SHA-256 (prefix) |
| :--- | :--- | :--- | :--- | :--- |
| `phonic_aegis_hex37_DIGITAL_TWIN_1080p30.mp4` | 1080p30 H.264 (`yuv420p`) | 30.00 s (900 frames) | 10.18 MB | `e1f795ea7ca9...` |
| `phonic_aegis_hex37_MASTER_validation_1080p60.mp4` | 1080p60 H.264 (`yuv420p`) | 20.52 s (1231 frames) | 8.10 MB | `2500a2704a17...` |
| `04_blender_assets/hex37_stack_master.blend` | Blender 5.3.1 Master Scene | 572 unique frames | 16 MB | `4a73c1607ab2...` |

Full end-to-end provenance hashes (CAD → SPICE → Physics → Scene → MP4) are locked in `SHA256_MANIFEST_DIGITAL_TWIN.txt` and `SHA256_MANIFEST.txt`.

## Verified Engineering Metrics
* **Mechanical & CAD (`01_cad_export/`):**
  * 37× Murata `MA40S4S` capsules extracted directly from KiCad 9.0 (`hex37_emitter.glb`, `hex37_carrier.glb`) at **10.1999–10.2000 mm** hexagonal pitch (`10.200 mm` spec).
  * Inter-board stack gap locked at **14.500 mm** (direct-XY `C100` clearance **2.33 mm**; mounting holes `H1–H4` at `±27.9 mm`; GLB-to-KiCad registration max error **0.0326 mm**).
* **Electrical Drive & Async Kill (`02_spice_drive/`):**
  * `ngspice-42` TC4427 12 V 3-level BTL (`D = 0.6664`) driving the `MA40S4S` Butterworth–Van Dyke model: **`v_btl_rms = 9.663 V`**, **`i_mot_rms = 8.990 mA`** (uniform grid; BVD ODE cross-check **1.05% NRMSE**).
  * Mid-pulse asynchronous `hw_safe_n` trip at **354.0 µs** engages TC4427 low-side dynamic braking (`14 Ω` path to GND), producing **-21.69 dB** motional ring-down across `+200..250 µs`.
* **Regime A+C — 3D Nonlinear Westervelt (`03_acoustic_fields/regime_ac_kwave.npz`):**
  * `k-Wave 0.6.2` (`96×96×160`, `dx = 1.50 mm`, `B/A = 0.4`, `alpha_coeff = 8.1875`, `Nt = 1084` / `649.8 µs`), driven by the verified BVD motional waveform at `+15.0°` commanded steer.
  * Peak near-field pressure `1704.3 Pa`; `+15.8°` measured peak at `z = 90 mm` (`439.3 Pa` / `146.8 dB SPL`); validated weak-shock 2nd harmonic **`2f0 (80 kHz @ z = 60 mm) = -16.80 dBc`**; post-kill acoustic decay at `z = 30 mm` (front arrives `441.3 µs`) = **-15.26 dB**.
* **Regime B — 3D Rayleigh–Sommerfeld Sweep (`03_acoustic_fields/regime_b_xz_slices.npz`):**
  * Unquantized KiCad coordinates with `HANN025` taper, `J1` circular piston directivity, and ISO 9613-1 attenuation across `-15°..+15°` (180 angles; `-3 / -6 / -12 dB` 3D Fresnel shells, max VTI boundary `-14.16 dB` with zero shell clipping).
  * At `r = 0.60 m`: Nominal broadside **HPBW = 9.00°, PSL = -33.74 dB**; Nominal `±15.0°` steers to **`±14.62°`** (`±0.38°` piston pull-in, **HPBW = 9.25°, PSL = -29.02 dB**).
  * Uncalibrated Murata part-to-part Monte Carlo (`MC_seed42`, `±3 dB` SPL / `±10°` phase) degrades `+15.0°` PSL from `-29.02 dB` to **`-20.84 dB`**.

## Explicit Verification Boundaries & Caveats
1. **Spatial Nyquist Ceiling (`f_Nyq = 114.6 kHz`):** At `dx = 1.50 mm` and `c0 = 343.8 m/s`, `2f0 = 80 kHz` is resolved, whereas **`3f0 = 120 kHz` exceeds Nyquist** and is excluded from quantitative claims.
2. **Voxel Snapping (`±0.75 mm`):** Source-grid quantization combined with the `0.89°` angular bin step at `z = 90 mm` accounts for `+15.8°` vs. `+15.0°` in Regime A+C (exact unquantized coordinates are used in Regime B).
3. **Unbaffled Additive Velocity Source:** `k-Wave` `u_mode = "additive"` radiates bidirectionally into `±Z`, reducing forward SPL by ~6 dB relative to an ideal rigid infinite baffle.
4. **Uncalibrated Tolerance Floor:** Real arrays require per-channel phase/gain calibration or acceptance of the ~`8 dB` sidelobe degradation shown in `MC_seed42`.

## Reproduction Pipeline
1. `01_extract_hex37_hardware.py` — Parse KiCad 9.0 PCBs, audit `10.200 mm` pitch, export `hex37_coords.json` & `.glb`.
2. `02_spice_drive/hex37_drive_and_kill.cir` — Run `ngspice-42` 3-level BTL drive + `354.0 µs` async kill transient.
3. `03_regime_b_and_kwave_bench.py` & `03c_run_kwave_regime_ac.py` — Solve Regime B (`180` `.vti` + `.npz`) and Regime A+C (`k-Wave`).
4. `04a_extract_3d_assets.py` & `04c_build_master_blend_and_proof.py` — Build PLY isosurfaces, transparent RGBA textures, and `hex37_stack_master.blend`.
5. `05a_render_blender_shots.py` — Render 572 frames in Blender 5.3.1 Cycles OptiX (`32 spp`, RTX 3050 6GB).
6. `05b_composite_and_encode.py` — Composite frame-locked telemetry HUD and encode `phonic_aegis_hex37_DIGITAL_TWIN_1080p30.mp4`.
