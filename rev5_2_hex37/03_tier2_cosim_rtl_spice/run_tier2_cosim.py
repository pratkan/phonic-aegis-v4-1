#!/usr/bin/env python3
import json, math, shutil, subprocess, sys
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

T2 = Path(__file__).resolve().parent
RTL = T2.parent / "01_rtl_fpga_locked"
WORK = Path("/tmp/pa_tier2_vbuild")

def sh(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)
    if r.returncode != 0:
        print("FAIL:", cmd); print(r.stdout[-1500:]); print(r.stderr[-1500:]); sys.exit(r.returncode)
    return r.stdout

def main():
    if WORK.exists(): shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    for fn in ("tc4427_ma40s4s_bvd.inc", "tier2_verilator_host.cpp", "tier2_cosim.cir"):
        shutil.copy2(T2 / fn, WORK / fn)
    for fn in ("phonic_aegis_hex91_core.sv", "phonic_aegis_hex91_spi_top.sv"):
        shutil.copy2(RTL / fn, WORK / fn)

    print("[1/4] Verilating locked Rev 5.1 v4 RTL...")
    sh(["verilator", "--cc", "--exe", "--build", "-j", "0", "-O3",
        "--top-module", "phonic_aegis_hex91_spi_top",
        "phonic_aegis_hex91_core.sv", "phonic_aegis_hex91_spi_top.sv",
        "tier2_verilator_host.cpp", "-o", "tier2_sim"], WORK)

    print("[2/4] Running 4.8 ms cycle-accurate SPI + 91-ch RTL sim...")
    print(sh([str(WORK / "obj_dir" / "tier2_sim"), str(WORK)], WORK).strip())
    vm = json.loads((WORK / "verilator_metrics.json").read_text())

    print("[3/4] Running ngspice-42 analog/power/BVD co-sim...")
    sout = sh(["ngspice", "-b", "tier2_cosim.cir"], WORK)
    sv = {}
    for ln in sout.splitlines():
        if any(k in ln for k in ("NGSPICE_TIER2_OK", "v45_rms", "i45_rms", "p45_avg", "v0_rms", "i0_rms", "p0_avg", "vbus_min", "vbus_max")):
            print(" ", ln.strip())
        if "=" in ln:
            k = ln.split("=")[0].strip()
            if k in ("p45_avg", "p0_avg", "vbus_min", "vbus_max"):
                try: sv[k] = float(ln.split("=")[1].split()[0])
                except ValueError: pass

    print("[4/4] Analyzing SPICE waveforms & saving Tier 2 proofs...")
    d = np.loadtxt(WORK / "tier2_spice.dat", skiprows=1)
    ts, vd45, im45, vd0, im0, vbus = d[:, 0], d[:, 3], d[:, 4], d[:, 5], d[:, 6], d[:, 7]
    fs_u = 25e6
    tu = np.arange(0.0, 4.8e-3, 1.0 / fs_u)
    vd45u, im45u = np.interp(tu, ts, vd45), np.interp(tu, ts, im45)
    vd0u, im0u, vbusu = np.interp(tu, ts, vd0), np.interp(tu, ts, im0), np.interp(tu, ts, vbus)

    ss = (tu >= 0.8e-3) & (tu < 1.2e-3)
    v45_rms, i45_rms = float(np.sqrt(np.mean(vd45u[ss]**2))), float(np.sqrt(np.mean(im45u[ss]**2)))
    v0_rms, i0_rms = float(np.sqrt(np.mean(vd0u[ss]**2))), float(np.sqrt(np.mean(im0u[ss]**2)))
    p45_ac, p0_ac = i45_rms**2 * 1e6, i0_rms**2 * 1e6
    p45_tot, p0_tot = abs(sv.get("p45_avg", 0.0)) * 1e3, abs(sv.get("p0_avg", 0.0)) * 1e3
    vbus_min, vbus_max = sv.get("vbus_min", float(vbusu.min())), sv.get("vbus_max", float(vbusu.max()))
    droop_mv = (12.0 - vbus_min) * 1e3

    nss = int(ss.sum())
    fv, fi = np.abs(np.fft.rfft(vd45u[ss])) / nss, np.abs(np.fft.rfft(im45u[ss])) / nss
    faxis = np.fft.rfftfreq(nss, 1.0 / fs_u)
    b40, b120 = int(np.argmin(np.abs(faxis - 40e3))), int(np.argmin(np.abs(faxis - 120e3)))
    h3v = float(20 * np.log10(max(fv[b120] / fv[b40], 1e-9)))
    h3i = float(20 * np.log10(max(fi[b120] / fi[b40], 1e-9)))
    hann_r = i0_rms / max(i45_rms, 1e-12)

    env_t, env_e2 = np.zeros(120), np.zeros(120)
    for k in range(120):
        t0 = 1.2e-3 + k * 25e-6
        m = (tu >= t0) & (tu < t0 + 25e-6)
        env_t[k], env_e2[k] = (t0 + 12.5e-6) * 1e3, float(np.mean(im45u[m]**2))
    fe2 = np.abs(np.fft.rfft(env_e2[20:100])) / 80.0
    ha = {h: float((h * h) * fe2[2 * h]) for h in range(1, 5)}
    thd = 100.0 * math.sqrt(ha[2]**2 + ha[3]**2 + ha[4]**2) / max(ha[1], 1e-18)
    h2d = 20 * math.log10(max(ha[2] / max(ha[1], 1e-18), 1e-9))
    h3d = 20 * math.log10(max(ha[3] / max(ha[1], 1e-18), 1e-9))

    tk = vm["kill_ms"] * 1e-3
    ki = int(np.where(tu >= tk)[0][0])
    oi = ki
    while oi < len(tu) - 1 and abs(vd45u[oi]) > 0.5: oi += 1
    off_ns = float((tu[oi] - tk) * 1e9)
    pre_pk = float(np.max(np.abs(im45u[(tu >= tk - 50e-6) & (tu < tk)])))
    ri = len(tu) - 1
    while ri > ki and abs(im45u[ri]) < 0.10 * pre_pk: ri -= 1
    ring_us = float((tu[ri] - tk) * 1e6)

    res = {
        "verilator": vm,
        "spice_ss": {"v45_rms": round(v45_rms, 3), "i45_ma": round(i45_rms*1e3, 3), "p45_ac_mw": round(p45_ac, 2),
                     "p45_tot_mw": round(p45_tot, 2), "v0_rms": round(v0_rms, 3), "i0_ma": round(i0_rms*1e3, 3),
                     "p0_tot_mw": round(p0_tot, 2), "hann_ratio": round(hann_r, 3), "h3_v_dbc": round(h3v, 2), "h3_i_dbc": round(h3i, 2)},
        "pdn_91ch": {"vbus_min": round(vbus_min, 3), "vbus_max": round(vbus_max, 3), "droop_mv": round(droop_mv, 1)},
        "berktay_spice": {"thd_2to4k_pct": round(thd, 3), "h2_dbc": round(h2d, 2), "h3_dbc": round(h3d, 2)},
        "async_kill": {"drv_off_ns": round(off_ns, 1), "total_est_ns": round(off_ns + 11.714, 1), "ringdown_20db_us": round(ring_us, 1)},
    }
    (T2 / "tier2_results.json").write_text(json.dumps(res, indent=2), encoding="utf-8")

    md = (
        f"# Tier 2 Cycle-Accurate Co-Simulation Proof\n\n"
        f"- **Verilator RTL:** `STATUS={vm['status_hex']}` (`armed={vm['armed']}`, `mode={vm['mode_act']}`), "
        f"`{vm['ch_cycles']:,}` ch-cycles checked -> **`{vm['shoot_errs']}` shoot-through**, min dead-time **`{vm['min_dt_ns']} ns`**\n"
        f"- **Steady-State `ch 45` (Hann 1.0):** `{v45_rms:.2f} Vrms`, `{i45_rms*1e3:.2f} mA`, acoustic `{p45_ac:.1f} mW`, total 12V supply `{p45_tot:.1f} mW`, H3=`{h3v:.1f} dBc` (V) / `{h3i:.1f} dBc` (I)\n"
        f"- **Steady-State `ch 0` (Hann 0.25):** `{v0_rms:.2f} Vrms`, `{i0_rms*1e3:.2f} mA`, supply `{p0_tot:.1f} mW`, Hann I-ratio=`{hann_r:.3f}`\n"
        f"- **91-Ch Shared 12V PDN:** min `{vbus_min:.3f} V` (`-{droop_mv:.1f} mV` droop), max simultaneous edges `{vm['max_simul']}/91`\n"
        f"- **Live 40 kSPS SPI->RTL->TC4427->BVD Berktay THD (2-4 kHz):** **`{thd:.3f}%`** (`H2={h2d:.1f} dBc`, `H3={h3d:.1f} dBc`)\n"
        f"- **Clock-Stopped Async Kill (`t={vm['kill_ms']:.3f} ms`):** `{vm['kill_nz']}/91` active, TC4427 off in **`{off_ns:.1f} ns`** (`~{off_ns+11.714:.1f} ns` w/ ECP5 P&R), BVD `-20 dB` ring-down **`{ring_us:.1f} us`**\n"
    )
    (T2 / "TIER2_COSIM_REPORT.md").write_text(md, encoding="utf-8")
    print("\n" + md)

    tms = ts * 1e3
    fig, ax = plt.subplots(2, 2, figsize=(13.5, 9.0), dpi=160)
    zm = (tms >= 1.00) & (tms <= 1.06)
    ax[0,0].plot(tms[zm], vd45[zm], label="ch45 V_diff (Hann 1.0)")
    ax[0,0].plot(tms[zm], vd0[zm], alpha=0.85, label="ch0 V_diff (Hann 0.25)")
    ax[0,0].plot(tms[zm], im45[zm]*1e3, lw=1.8, label="ch45 BVD I_mot (mA)")
    ax[0,0].set_title("A. Real SPICE 3-Level BTL & BVD Current"); ax[0,0].set_xlabel("Time (ms)"); ax[0,0].grid(True, alpha=0.3); ax[0,0].legend(fontsize=8)

    ax[0,1].plot(env_t, env_e2 / env_e2.max(), "-o", ms=2.5, color="#2ca02c", label=f"SPICE BVD E^2(t) (THD={thd:.2f}%)")
    ax[0,1].set_title("B. Live 40 kSPS SPI->RTL->TC4427->BVD Envelope"); ax[0,1].set_xlabel("Time (ms)"); ax[0,1].grid(True, alpha=0.3); ax[0,1].legend(fontsize=8)

    pm = (tms >= 0.5) & (tms <= 4.7)
    ax[1,0].plot(tms[pm], vbus[pm], lw=1.0, label=f"12V Bus (droop=-{droop_mv:.1f} mV)")
    ax[1,0].axvline(vm["kill_ms"], color="#d62728", ls="--", label="Async Kill")
    ax[1,0].set_title("C. 91-Ch Shared 12V PDN Integrity"); ax[1,0].set_xlabel("Time (ms)"); ax[1,0].grid(True, alpha=0.3); ax[1,0].legend(fontsize=8)

    km = (tms >= 4.25) & (tms <= 4.55)
    ax[1,1].plot(tms[km], vd45[km], alpha=0.8, label="ch45 V_diff (V)")
    ax[1,1].plot(tms[km], im45[km]*1e3, color="#d62728", lw=1.6, label="ch45 I_mot Ring-Down (mA)")
    ax[1,1].axvline(vm["kill_ms"], color="black", ls="--", label=f"CLK HALT + EN_GATE=0 ({off_ns:.0f} ns)")
    ax[1,1].set_title(f"D. Clock-Stopped Async Kill (-20dB in {ring_us:.0f} us)"); ax[1,1].set_xlabel("Time (ms)"); ax[1,1].grid(True, alpha=0.3); ax[1,1].legend(fontsize=8)

    plt.suptitle("Phonic Aegis v5.2 — Tier 2 Verilator RTL + ngspice-42 Co-Simulation Proof", fontsize=13, fontweight="bold")
    plt.tight_layout(rect=[0, 0, 1, 0.96])
    figp = T2 / "tier2_rtl_spice_cosim.png"
    plt.savefig(figp)
    print("SAVED_FIGURE:", figp)

if __name__ == "__main__":
    main()
