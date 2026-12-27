# Tier 1 First-Principles Multi-Physics & Unclipped Pareto Front Proof

- **Evaluated Genomes:** 34 | **Physically Feasible:** 4 | **Pareto-Optimal (Rank 1):** 4

## 1. Key Architecture Audit (Rayleigh-Corrected @ z = 2.0 m)

| Architecture | Dia (mm) | Vrms/SOA | Power (W) | BVD BW (kHz) | PSL @ 15 deg | Carrier @ 2m | Audio @ 2m | Est. BOM (INR) | Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `v4.1_Baseline_8ch_32el` | 264.0 | 48.0/18.0 | 80.81 | 1.91 | 17.0 dB | 136.1 dB | 92.3 dB | 7,000 | FAIL:soa,bw,no_gl_15deg |
| `v5.1_Monolithic_Hex91_TCT40` | 181.5 | 9.35/18.0 | 12.3 | 2.05 | -18.8 dB | 128.0 dB | 76.1 dB | 50,600 | FAIL:bw,bidir_rx |
| `Hex19_MA40S4S_12V_3L_BTL_SOM` | 51.0 | 9.35/10.0 | 3.62 | 3.58 | -25.1 dB | 118.3 dB | 56.6 dB | 17,700 | PASS (PARETO) |
| `Hex37_MA40S4S_12V_3L_BTL_SOM` | 71.4 | 9.35/10.0 | 5.72 | 3.58 | -27.9 dB | 124.6 dB | 69.2 dB | 22,800 | PASS (PARETO) |
| `Hex61_MA40S4S_12V_3L_BTL_SOM` | 91.8 | 9.35/10.0 | 8.53 | 3.58 | -28.4 dB | 129.2 dB | 78.3 dB | 29,700 | PASS (PARETO) |
| `Hex91_MA40S4S_12V_3L_BTL_SOM` | 112.2 | 9.35/10.0 | 12.04 | 3.58 | -34.3 dB | 132.6 dB | 85.3 dB | 38,200 | PASS (PARETO) |

## 2. Quantized 11-Bit FPGA (`gduty 0..833`) Berktay-PWAM Distortion Proof (m = 0.80, 1 kHz, MA40S4S BVD)

| Modulation Scheme | Speech THD (2-4 kHz) | BVD-Filtered THD (2-9 kHz) | Speech THD+N (0.3-3.5 kHz) | H2 (dBc) | H3 (dBc) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `raw_dsb_am` | **56.901%** | **41.905%** | **41.866%** | -8.28 dBc | -15.72 dBc |
| `sqrt_am_only` | **34.537%** | **26.669%** | **26.648%** | -11.5 dBc | -36.97 dBc |
| `berktay_pwam_11bit` | **0.297%** | **2.11%** | **0.193%** | -58.04 dBc | -56.67 dBc |
| `berktay_pwam_11bit_dsm1` | **0.045%** | **0.401%** | **0.095%** | -88.1 dBc | -76.01 dBc |
