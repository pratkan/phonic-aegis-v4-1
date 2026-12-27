# Phonic Aegis Rev 5.2 (Hex-37) — Staged Bring-Up & Safety Playbook

> **Golden Rule:** Never mate Board A to Board B or seat the Colorlight i9 SOM until the prior stage passes on a current-limited bench PSU.

## Stage 0 — Bare-Board Continuity (Unpowered)
1. **Rail-to-GND Shorts:** Confirm `> 10 kΩ` on Board B (`VBUS_12V`, `+12V_ARRAY`, `+5V_DIG`, `+5V_ANA_FILT`, `+3V3_DIG`, `+3V3_ANA` to `GND`) and Board A (`+12V_ARRAY` to `GND`).
2. **Star Ground & Polarity:** Confirm `R1` (`0 Ω`) is the sole `GND`–`AGND` bridge; check cathode marks on `D1`/`D2` (`SS34`) and `D3` (`SMBJ15A`); verify `J1`/`J2` pin-1 alignment and `4× M2.5` standoff clearance (`±27.9 mm`).

## Stage 1 — Board B Discrete Power & Safety Interlock (No SOM, No Board A)
1. Apply **`12.0 V / 150 mA` limit** to `J4` (`BAT_3S_11.1V`) — or connect a 12 V USB-C PD source to `J3` (`U1` `CH221K` negotiates `VBUS_12V` → `D1`/`D2` OR-ing → `+12V_ARRAY`).
2. Verify regulated rails:
   - `U9` (`TPS54302DDCR`): `+5V_DIG = 5.00 V ± 2%` and `+5V_ANA_FILT` (post-`FB1`) `= 5.00 V ± 2%`.
   - `U10` (`AMS1117-3.3`): `+3V3_DIG = 3.30 V ± 2%`.
   - `U11` (`AP2112K-3.3`): `+3V3_ANA = 3.30 V ± 1%` (`< 5 mVpp` ripple).
3. **Hardware Safety Chain (`U5` `TPS3808G01` + `U12` `SN74LVC1G08` + `U13` `SN74LVC1G04`):**
   - With `J5` (E-Stop) closed and `12.0 V` applied: confirm `PG_12V = 3.3 V`, `EN_GATE_IN = 3.3 V`, `FAULT_IN = 0 V`.
   - Open `J5`: confirm `EN_GATE_IN` drops to `0 V` (`< 1 µs`).
   - Close `J5` and ramp PSU `< 9.5 V` (`UVLO_SENSE` threshold): confirm `U5` de-asserts `PG_12V` and asserts `FAULT_IN = 3.3 V`.

## Stage 2 — Colorlight i9 v7.2 Flash & PLL Lock
1. Power off, seat `Colorlight i9 v7.2` into `U2`, power on at **`12.0 V / 350 mA`**.
2. Flash bitstream: `openFPGALoader -c cmsisdap --unprotect-flash -f 06_rtl_alignment/phonic_aegis_hex37_i9.bit`.
3. **Pass:** Colorlight i9 **SOM onboard LED** (`L2`, `dbg_hb_led` — not Board B `D2` `SS34`) blinks at **`1.49 Hz`** (`25 MHz -> 100.000 MHz` `EHXPLLL` locked).

## Stage 3 — ESP32-S3 SPI & Hardware Kill-Latch Test
1. Flash `U3` (`ESP32-S3-WROOM-1`), verify `U4` (`BME680` LGA-8) I2C ACK (`0x76`/`0x77`).
2. Read FPGA status (`0x004`) over `10 MHz` Mode-0 SPI (`hw_safe_n_out=1`, `armed_out=0`), issue `ARM`, then open `J5`: verify `en_gate_in -> hw_safe_n_out` drop `< 20 ns` (`14.21 ns` post-route worst-case).

## Stage 4 — Tier-3 Differential Piezo AFE & PCM1808 Audit
1. Inject `10 mVpp` differential sine at `J6` (`Thyroid_Sternum`): confirm `~10×` (`20 dB`) gain across `U6`/`U7` (`OPA2172`) at `500 Hz`, `-3 dB` LPF at `3.8 kHz`, `> 40 dB` rejection at `40 kHz`.
2. Common-mode tie (`100 mVpp` @ `50 Hz`/`1 kHz`): confirm `> 50 dB` CMRR and clean 24-bit I2S frames from `U8` (`PCM1808PWR`).

## Stage 5 — Board A Mate & Single-Channel 40 kHz BTL Check
1. Power off, mate Board A via `J1`/`J2` + `4× M2.5` standoffs. Power on at **`12.0 V / 500 mA`** (`armed_out=0`): confirm all `74` `TC4427AEOA713` inputs sit at `0.00 V` via `RN1`–`RN19`.
2. Enable `CH0` (`LS1`) at `25%` duty: verify **`40.000 kHz`** (`24 Vpp` BTL, `40 ns` dead-time) across `LS1`, then sweep `CH0`–`CH36` individually.

## Stage 6 — Full Hex-37 Focal & Load E-Stop Verification
1. Raise PSU limit to **`12.0 V / 2.5 A`**, load Hann focal profile (`z = 120 mm`), confirm `TC4427AEOA713` case `< 55 °C` and Board B `+12V_ARRAY` trunk temperature `< 45 °C`.
2. Open `J5` under full 37-ch load: confirm carrier collapses to `0 Vpp` in `< 100 ns` with `+12V_ARRAY` overshoot clamped `< 15 V` by `D3` (`SMBJ15A`).
