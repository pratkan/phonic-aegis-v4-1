# Tier 2 Cycle-Accurate Co-Simulation Proof

- **Verilator RTL:** `STATUS=0x3412035` (`armed=True`, `mode=2`), `43,680,000` ch-cycles checked -> **`0` shoot-through**, min dead-time **`4170 ns`**
- **Steady-State `ch 45` (Hann 1.0):** `9.64 Vrms`, `9.21 mA`, acoustic `84.9 mW`, total 12V supply `115.7 mW`, H3=`-71.9 dBc` (V) / `-98.1 dBc` (I)
- **Steady-State `ch 0` (Hann 0.25):** `4.83 Vrms`, `2.75 mA`, supply `37.4 mW`, Hann I-ratio=`0.299`
- **91-Ch Shared 12V PDN:** min `11.984 V` (`-16.5 mV` droop), max simultaneous edges `6/91`
- **Live 40 kSPS SPI->RTL->TC4427->BVD Berktay THD (2-4 kHz):** **`9.293%`** (`H2=-22.6 dBc`, `H3=-25.5 dBc`)
- **Clock-Stopped Async Kill (`t=4.300 ms`):** `0/91` active, TC4427 off in **`120.0 ns`** (`~131.7 ns` w/ ECP5 P&R), BVD `-20 dB` ring-down **`201.3 us`**
