# Tier 3 Closed-Loop Differential AFE, Q15 DSP & Stability Proof

- **ngspice-42 Diff AFE (1% Mismatch):** Gain=`19.97 dB`, Speech CMRR=`54.73 dB` min (spec `>28 dB`), 40 kHz rejection=`40.79 dB` DM / `95.52 dB` CM
- **Bit-Exact Pre-Whitened Q15 16-Tap NLMS (`48 kHz`):** ERLE=`60.74 dB`, Sub-vocal SNR `-6.58 dB` -> **`54.16 dB`** (`+60.74 dB`)
- **4-Sample (`83.3 us`) Look-Ahead Impact Clamper:** **`93.98 dB`** below `0 dBFS` (spec `>85 dB`, inside `333.3 us` budget)
- **Closed-Loop Larsen Stability (`tau=333.3 us`):** Uncompensated `+20.0 dB` (UNSTABLE) -> Compensated peak **`-68.09 dB`**, Gain Margin **`+68.09 dB`** (UNCONDITIONALLY STABLE)
