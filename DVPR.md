# Design Verification Plan & Report (DVPR)
**Project:** Phonic Aegis v4.1 — 32-Transducer 40 kHz Phased-Array Ultrasonic Emitter  
**PCB / Schematic:** `phonic_aegis_v4_1.kicad_pcb` / `phonic_aegis_v4_1.kicad_sch`  
**Verification Date:** 2026-12-07  
**Board Outline & Stackup:** `151.63 mm × 168.01 mm` · 2-Layer FR-4 (`F.Cu` / `B.Cu`, 1.6 mm)

---

## 1. Automated Verification Scorecard

| Verification Gate | Acceptance Criterion | Measured Result | Status |
| :--- | :--- | :--- | :--- |
| **Schematic ERC** | 0 Errors, 0 Warnings | Errors: `0` · Warnings: `0` | **PASS (0 Errors, 0 Warnings)** |
| **PCB DRC** | 0 Violations, 0 Unconnected, 0 Footprint Errors | Violations: `0` · Unconnected: `0` | **PASS (0 Violations)** |
| **Netlist KCL Audit** | 0 Floating Passives across all 99 components | 99/99 parts verified, 0 floating passives | **PASS** |
| **SPICE & 50-Corner MC** | Net DC charge ≤ 0.5 µC; `R_DMP` 82R ≤ 62.5 mW | DC charge: `0.0008 µC` · `R_DMP`: `13.27 mW` · `V_pk`: `12.16–13.20 V` | **PASS** |
| **Acoustic Beamformer** | 32× `TCT40-16T` (`8×4`), 8-ch grouped steering | Pitch: `17.15×17.15 mm` · Axial Peak: `141.47 dB SPL` | **VERIFIED** |
| **MFG Release Pack** | Gerber RS-274X, Excellon, STEP, JLCPCB & PCBWay BOM/CPL | `99` placements (`21` BOM lines) · `26` SHA-256 files | **RELEASED** |

---

## 2. 40 kHz Phased-Array Beam Steering Benchmark (`Z = 150 mm`)

Extracted directly from `phonic_aegis_v4_1.kicad_pcb` transducer coordinates ($c = 343.2\text{ m/s}$, $\lambda = 8.58\text{ mm}$):

| Target Angle | 8-Ch Actual Peak | 8-Ch Peak SPL | -3 dB HPBW | Peak Side/Grating Lobe | 32-Ch Ideal SPL |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 0.0° | -4.5° | 139.62 dB | 14.0° | 0.86 dB (@ 18.0°) | 147.00 dB |
| 10.0° | 10.5° | 139.93 dB | 10.5° | 1.91 dB (@ -14.0°) | 146.41 dB |
| 15.0° | 14.5° | 141.88 dB | 10.0° | -0.06 dB (@ -15.0°) | 145.62 dB |
| 20.0° | 20.5° | 140.26 dB | 4.5° | 1.57 dB (@ 14.0°) | 144.36 dB |
| 30.0° | 31.0° | 133.81 dB | 4.5° | 6.81 dB (@ 17.5°) | 140.05 dB |

Interactive 3D beam-steering & grating-lobe visualizer: [`docs/acoustic_sim.html`](docs/acoustic_sim.html)

---

## 3. Manufacturing Release Package (`release/mfg_v4_1/`)

| Deliverable | Size | SHA-256 Digest |
| :--- | :---: | :--- |
| `_raw_exports\kicad_pos_raw.csv` | 7.4 KB | `96d7e3fd5ef3394e3de726d0da925ddea186befe6cbe193fd9cd07668fbabddf` |
| `_raw_exports\sch_bom_raw.csv` | 6.8 KB | `36d54f5544e6f373568908840d534510e1dafaa3c1a015788cc802d30a15c184` |
| `_raw_gerbers\phonic_aegis_v4_1-B_Cu.gbl` | 380.1 KB | `643319ed9420674584cb7eb6afe61af4802dae3e86790c18dcf3432f7b352521` |
| `_raw_gerbers\phonic_aegis_v4_1-B_Mask.gbs` | 8.6 KB | `d9cea3a37edb070e367d365b6cb7ce6928d51095383ea769933df1b5dafad9ba` |
| `_raw_gerbers\phonic_aegis_v4_1-B_Paste.gbp` | 0.5 KB | `19ff8a3a87c471ef9ce63a3f63c1a1a9c5c814989700867f5d579dfcffb502b7` |
| `_raw_gerbers\phonic_aegis_v4_1-B_Silkscreen.gbo` | 8.6 KB | `ee9300593f68c253853651d8113d196bc9fd79c0f1dda2b5bd50219c24761c3f` |
| `_raw_gerbers\phonic_aegis_v4_1-Edge_Cuts.gm1` | 0.7 KB | `0baba2b82cbfe9eaf35b1543d6466ed9001851c58e615b36f9d37a43b9ce8ec4` |
| `_raw_gerbers\phonic_aegis_v4_1-F_Cu.gtl` | 56.6 KB | `b9b3fea315061e0404674e8de1fbf6a14f2a2697cb5033718edc9a1ef287b2aa` |
| `_raw_gerbers\phonic_aegis_v4_1-F_Mask.gts` | 13.4 KB | `d148759e2ac7d73b6a10255d02fc9f7e4f0800e00b045ee3c2ef31704be45b84` |
| `_raw_gerbers\phonic_aegis_v4_1-F_Paste.gtp` | 5.7 KB | `c22854213e655ce836031fc6e1a4d1cb5675abb035e555b2cc17c7aeea6a5c97` |
| `_raw_gerbers\phonic_aegis_v4_1-F_Silkscreen.gto` | 261.3 KB | `358e780c200d63207c24d45b54c488caf31bfa9019e4dfecb7b8444628bf5c9b` |
| `_raw_gerbers\phonic_aegis_v4_1-job.gbrjob` | 2.8 KB | `261b1c9ffb4e9d7af0d2b07eb53187f6463f2986c30ee218e65d0a6e9f84330b` |
| `_raw_gerbers\phonic_aegis_v4_1-NPTH-drl_map.pdf` | 3.4 KB | `6867c4fe27c67af1a7ee7ca1e6acaae573d359b22e23aaa298be87b1572b5f61` |
| `_raw_gerbers\phonic_aegis_v4_1-NPTH.drl` | 0.3 KB | `4599d74a673f20b2e1348de544078c20c2e20efafdc07a94985b3574806d9f54` |
| `_raw_gerbers\phonic_aegis_v4_1-PTH-drl_map.pdf` | 29.3 KB | `0b878d6c035cd5ec3d881cd258b19876866ad79a0a2cc5cefdafe8d3202e758d` |
| `_raw_gerbers\phonic_aegis_v4_1-PTH.drl` | 5.0 KB | `a8c05588ffa0bccced105915a531bc3aeef47549e4e8ccdeb78035afb2d163eb` |
| `DRC_RELEASE_GATE.rpt` | 0.2 KB | `112e97feddc7befbc648bdb087ffd5ddd3e6f601a04bbb935a27a50b30b3fe91` |
| `JLCPCB\phonic_aegis_v4_1_JLCPCB_BOM.csv` | 1.5 KB | `a4472ded39c17de99f9cccdae5f5e85c227c7847c364c7efcd1d4923fc880c01` |
| `JLCPCB\phonic_aegis_v4_1_JLCPCB_CPL.csv` | 3.8 KB | `68d20b3b0a29e393cf57c5b9b66133194c9585dd6a08749e045d388c79cc2397` |
| `JLCPCB\phonic_aegis_v4_1_JLCPCB_Gerbers.zip` | 140.3 KB | `b25297b9e043ed616c1c8af96822e7b5269de3773ead66d83e9aec9d8e4334f6` |
| `PCBWay\phonic_aegis_v4_1_Assembly_Bottom.pdf` | 74.4 KB | `52d959810d104f92a534e712dee05457eee0b60b75e2c23ac2ca2f443e70411f` |
| `PCBWay\phonic_aegis_v4_1_Assembly_Top.pdf` | 177.3 KB | `5de037eb84bfdfea0e7151748a9b5900f66e5be21752a61c733305af35c2b334` |
| `PCBWay\phonic_aegis_v4_1_PCBWay_BOM.csv` | 1.8 KB | `508e2c7649e0243b5c87e11618ea8fc40f1b22ff7d49c8924b4c998002ef08a3` |
| `PCBWay\phonic_aegis_v4_1_PCBWay_Centroid.csv` | 6.1 KB | `62ecdb02c9d9a2f3f059a351c08a12d780e3e81967987a22e9f80b1d1e8eafcb` |
| `PCBWay\phonic_aegis_v4_1_PCBWay_Gerbers.zip` | 168.1 KB | `a6ef98ef97b98312ba06df64606a90b7154e15e8288a41f06d9e7225ead96d04` |
| `phonic_aegis_v4_1.step` | 3770.8 KB | `1551ccdf95fa0f9454a4cfada04cf4172921b840fc57f506ae48868b2aab1031` |
