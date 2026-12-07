import ctypes
import json
import math
import os
import random
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np

PRJ_DIR = Path(__file__).resolve().parent.parent
SCH_PATH = PRJ_DIR / "phonic_aegis_v4_1.kicad_sch"
RES_DIR = PRJ_DIR / "verification" / "results"
DOCS_DIR = PRJ_DIR / "docs"
RES_DIR.mkdir(parents=True, exist_ok=True)
DOCS_DIR.mkdir(parents=True, exist_ok=True)

# === CALIBRATED FROM placed_bom.csv ===
V_SUPPLY = 12.0          # Driver rail voltage (V) — adjust if U_BUCK1/J_PWR1 is 5V or 15V
F_DRIVE = 40_000.0       # 40 kHz ultrasonic carrier (Hz)
C_BLK_NOM = 1.0e-6       # C_BLK1..8: 1uF 100V WIMA film (F)
R_DMP_NOM = 82.0         # R_DMP1..8: 82 Ohm 0805 (Ohms)
R_DMP_MAX_W = 0.125      # 0805 continuous rating (W); 50% derating = 62.5 mW
TRANSDUCERS_PER_CH = 4   # 32 TCT40-16T elements / 8 channels = 4 parallel per channel

# Single TCT40-16T BVD parameters -> scaled for 4 parallel elements per channel
BVD_C0 = 2.0e-9 * TRANSDUCERS_PER_CH
BVD_RM = 500.0 / TRANSDUCERS_PER_CH
BVD_LM = 120e-3 / TRANSDUCERS_PER_CH
BVD_CM = 132e-12 * TRANSDUCERS_PER_CH

# Board decoupling from BOM: 8x 10uF (CB_*) + 8x 100nF (CH_*)
C_BULK_TOTAL = 80.0e-6
C_BULK_ESR = 0.03
L_RAIL_TRACE = 15.0e-9

LIMITS = {
    "max_dc_charge_uC": 0.5,
    "max_rdmp_power_W": R_DMP_MAX_W * 0.5,
    "max_stuck_drv_dc_uA": 5.0,
    "max_rail_droop_V": 0.50,
}

_NGSPICE_DLL = None
_NGSPICE_CBS = None


def audit_schematic_netlist():
    cli = shutil.which("kicad-cli") or r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"
    xml_out = RES_DIR / "netlist.xml"
    subprocess.run([cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", str(xml_out), str(SCH_PATH)], check=True)

    root = ET.parse(xml_out).getroot()
    comps = {c.attrib["ref"]: c.findtext("value", "") for c in root.findall(".//components/comp")}
    floating_passives = []
    rdmp_nets = {}

    for net in root.findall(".//nets/net"):
        name = net.attrib.get("name", "")
        nodes = [(n.attrib["ref"], n.attrib["pin"]) for n in net.findall("node")]
        for ref, pin in nodes:
            if ref.startswith("R_DMP"):
                rdmp_nets.setdefault(ref, {})[pin] = name
        if len(nodes) == 1 or name.lower().startswith("unconnected-"):
            for ref, pin in nodes:
                if ref.startswith(("R", "C", "L", "D")):
                    floating_passives.append(f"{ref} ({comps.get(ref,'')}) Pin {pin} -> '{name}'")

    audit = {
        "component_count": len(comps),
        "floating_passives": floating_passives,
        "rdmp_pin_nets": rdmp_nets,
        "status": "PASS" if not floating_passives else "FAIL",
    }
    (RES_DIR / "topology_audit.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
    print(f"[1/4 AUDIT] Parts: {len(comps)} | Floating passives: {len(floating_passives)} | Status: {audit['status']}")
    for item in floating_passives:
        print(f"      -> OPEN NODE: {item}")
    return audit


def get_ngspice():
    for c in (shutil.which("ngspice"), shutil.which("ngspice_con")):
        if c:
            return ("cli", c)
    dll_path = Path(r"C:\Program Files\KiCad\9.0\bin\ngspice.dll")
    if dll_path.exists():
        return ("dll", str(dll_path))
    raise FileNotFoundError("ngspice not found")


def run_spice(spec, netlist: str, out_dat: Path) -> np.ndarray:
    global _NGSPICE_DLL, _NGSPICE_CBS
    kind, target = spec
    if kind == "cli":
        with tempfile.TemporaryDirectory() as tmp:
            cir = Path(tmp) / "tb.cir"
            cir.write_text(netlist, encoding="utf-8")
            subprocess.run([target, "-b", str(cir)], check=True, capture_output=True)
            return np.loadtxt(out_dat)

    if _NGSPICE_DLL is None:
        os.add_dll_directory(str(Path(target).parent))
        dll = ctypes.CDLL(target)
        SC = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
        CE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
        _NGSPICE_CBS = (SC(lambda m, i, u: 0), SC(lambda m, i, u: 0), CE(lambda s, im, q, i, u: 0))
        dll.ngSpice_Init(_NGSPICE_CBS[0], _NGSPICE_CBS[1], _NGSPICE_CBS[2], None, None, None, None)
        _NGSPICE_DLL = dll

    circ_lines, wrdata_cmd, in_ctrl = [], None, False
    for raw in netlist.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.lower().startswith(".control"):
            in_ctrl = True
            continue
        if line.lower().startswith(".endc"):
            in_ctrl = False
            continue
        if in_ctrl:
            if line.lower().startswith("wrdata "):
                wrdata_cmd = line
            continue
        circ_lines.append(line)

    c_arr = (ctypes.c_char_p * (len(circ_lines) + 1))(*[s.encode("utf-8") for s in circ_lines], None)
    _NGSPICE_DLL.ngSpice_Circ(c_arr)
    _NGSPICE_DLL.ngSpice_Command(b"set wr_singlescale")
    _NGSPICE_DLL.ngSpice_Command(b"run")
    _NGSPICE_DLL.ngSpice_Command(wrdata_cmd.encode("utf-8"))
    _NGSPICE_DLL.ngSpice_Command(b"destroy all")
    _NGSPICE_DLL.ngSpice_Command(b"remcirc")
    return np.loadtxt(out_dat)


def make_ch_netlist(out_dat: Path, c_blk=C_BLK_NOM, r_dmp=R_DMP_NOM, c0=BVD_C0, rm=BVD_RM, lm=BVD_LM, cm=BVD_CM, mode="nominal", t_stop="1.2m", t_step="1u"):
    if mode == "nominal":
        drv = f"(time < 200u) ? ({V_SUPPLY/2:.4f} + {V_SUPPLY/2:.4f}*tanh(25*sin(2*3.14159265*{F_DRIVE}*time))) : 0"
    else:
        drv = f"{V_SUPPLY:.4f} * (1 - exp(-time/2u))"
    cblk = "R_cblk_short n_drv n_cb 0.05" if mode == "fault_shorted_cblk" else f"C_blk n_drv n_cb {c_blk:.6e}"
    # Series R_DMP (82 Ohm) between C_BLK (1uF) and 4-parallel TCT40-16T transducer bank
    return f"""* Phonic Aegis v4.1 Calibrated Channel Testbench ({mode})
B_drv n_drv_ideal 0 V = {drv}
R_drv_out n_drv_ideal n_drv 6
{cblk}
R_dmp n_cb n_sense {r_dmp:.4f}
V_sense n_sense n_load 0
C0 n_load 0 {c0:.6e}
Rm n_load n_m1 {rm:.4f}
Lm n_m1 n_m2 {lm:.6e}
Cm n_m2 0 {cm:.6e}
.tran {t_step} {t_stop} uic
.control
set wr_singlescale
run
wrdata {out_dat.as_posix()} v(n_load) i(v_sense) v(n_cb)
quit
.endc
.end
"""


def make_rail_netlist(out_dat: Path):
    drv = f"(time < 200u) ? (0.5 + 0.5*tanh(25*sin(2*3.14159265*{F_DRIVE}*time))) : 0"
    chs = []
    for ch in range(8):
        chs.append(
            f"B_ch{ch} n_drv{ch} 0 V = v(n_rail) * ({drv})\n"
            f"R_out{ch} n_drv{ch} n_cb{ch} 6\n"
            f"C_blk{ch} n_cb{ch} n_d{ch} {C_BLK_NOM:.6e}\n"
            f"R_dmp{ch} n_d{ch} n_ld{ch} {R_DMP_NOM:.4f}\n"
            f"C0_{ch} n_ld{ch} 0 {BVD_C0:.6e}\n"
            f"Rm_{ch} n_ld{ch} n_m1_{ch} {BVD_RM:.4f}\n"
            f"Lm_{ch} n_m1_{ch} n_m2_{ch} {BVD_LM:.6e}\n"
            f"Cm_{ch} n_m2_{ch} 0 {BVD_CM:.6e}\n"
            f"B_isup{ch} n_rail 0 I = max(0, (v(n_drv{ch}) - v(n_cb{ch})) / 6)\n"
        )
    return f"""* 8-Channel Simultaneous Burst Rail Droop
V_jpwr n_src 0 DC {V_SUPPLY}
R_src n_src n_l1 0.12
L_trace n_l1 n_rail {L_RAIL_TRACE:.6e}
R_esr n_rail n_cap {C_BULK_ESR}
C_bulk n_cap 0 {C_BULK_TOTAL:.6e} IC={V_SUPPLY}
{"".join(chs)}
.tran 1u 400u uic
.control
set wr_singlescale
run
wrdata {out_dat.as_posix()} v(n_rail) v(n_ld0)
quit
.endc
.end
"""


def ds(arr, n=450):
    s = max(1, len(arr) // n)
    return [round(float(x), 6) for x in arr[::s]]


def run_all():
    audit = audit_schematic_netlist()
    spec = get_ngspice()
    sim = {"tests": {}, "checks": []}

    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)

        # Test 1: Nominal 40 kHz 8-cycle burst into 4x parallel TCT40-16T
        dat = td / "nom.dat"
        d = run_spice(spec, make_ch_netlist(dat, mode="nominal"), dat)
        t, v_ld, i_ld = d[:, 0], d[:, 1], d[:, 2]
        q_uC = abs(float(np.trapezoid(i_ld, t))) * 1e6
        p_rdmp = float(np.mean((i_ld ** 2) * R_DMP_NOM))
        v_pk = float(np.max(np.abs(v_ld)))
        post = np.where(t >= 200e-6)[0]
        abv = np.where(np.abs(v_ld[post]) > 0.05 * v_pk)[0]
        rd_us = float((t[post[abv[-1]]] - 200e-6) * 1e6) if len(abv) else 0.0

        sim["tests"]["nominal"] = {
            "label": "Nominal 40 kHz Burst (8 Cycles -> 4x Parallel TCT40-16T)",
            "t_us": ds(t * 1e6), "v_load_V": ds(v_ld), "i_load_mA": ds(i_ld * 1e3),
            "metrics": {"v_peak_V": round(v_pk, 3), "q_net_uC": round(q_uC, 4), "p_rdmp_rms_mW": round(p_rdmp * 1e3, 3), "ringdown_5pct_us": round(rd_us, 1)},
        }
        sim["checks"].append({"name": "Net DC Charge Balance", "measured": f"{q_uC:.4f} uC", "limit": f"<= {LIMITS['max_dc_charge_uC']} uC", "pass": q_uC <= LIMITS["max_dc_charge_uC"]})
        sim["checks"].append({"name": "R_DMP (82R 0805) Power", "measured": f"{p_rdmp*1e3:.2f} mW", "limit": f"<= {LIMITS['max_rdmp_power_W']*1e3:.1f} mW", "pass": p_rdmp <= LIMITS["max_rdmp_power_W"]})

        # Test 2: Stuck Driver + Healthy 1uF Film C_BLK
        dat = td / "stuck.dat"
        d = run_spice(spec, make_ch_netlist(dat, mode="fault_stuck_drv", t_stop="2m"), dat)
        t, v_ld, i_ld = d[:, 0], d[:, 1], d[:, 2]
        leak_uA = abs(float(np.mean(i_ld[-50:]))) * 1e6
        sim["tests"]["fault_stuck_drv"] = {
            "label": "FMEA: Stuck-High Driver (1uF Film C_BLK Blocking Active)",
            "t_us": ds(t * 1e6), "v_load_V": ds(v_ld), "i_load_mA": ds(i_ld * 1e3),
            "metrics": {"steady_state_dc_uA": round(leak_uA, 4)},
        }
        sim["checks"].append({"name": "FMEA Stuck-Driver Leakage", "measured": f"{leak_uA:.3f} uA", "limit": f"<= {LIMITS['max_stuck_drv_dc_uA']} uA", "pass": leak_uA <= LIMITS["max_stuck_drv_dc_uA"]})

        # Test 3: Shorted C_BLK + Stuck Driver
        dat = td / "short.dat"
        d = run_spice(spec, make_ch_netlist(dat, mode="fault_shorted_cblk", t_stop="1m"), dat)
        t, v_ld, i_ld = d[:, 0], d[:, 1], d[:, 2]
        sim["tests"]["fault_shorted_cblk"] = {
            "label": "FMEA: Shorted C_BLK + Stuck Driver (Capacitive Piezo Open at DC)",
            "t_us": ds(t * 1e6), "v_load_V": ds(v_ld), "i_load_mA": ds(i_ld * 1e3),
            "metrics": {"steady_dc_mA": round(abs(float(np.mean(i_ld[-50:]))) * 1e3, 3), "peak_inrush_mA": round(float(np.max(np.abs(i_ld))) * 1e3, 1)},
        }

        # Test 4: 8-Channel Simultaneous Burst Rail Droop (32 Transducers Firing Together)
        dat = td / "rail.dat"
        d = run_spice(spec, make_rail_netlist(dat), dat)
        t, v_rail, v_ld0 = d[:, 0], d[:, 1], d[:, 2]
        droop_V = float(V_SUPPLY - np.min(v_rail))
        sim["tests"]["rail_8ch"] = {
            "label": "All 32 Transducers Firing Simultaneously: Rail Droop (80 uF Decoupling)",
            "t_us": ds(t * 1e6), "v_rail_V": ds(v_rail), "v_load_V": ds(v_ld0),
            "metrics": {"min_rail_V": round(float(np.min(v_rail)), 3), "rail_droop_mV": round(droop_V * 1e3, 1)},
        }
        sim["checks"].append({"name": "32-TCT Burst Rail Droop", "measured": f"{droop_V*1e3:.1f} mV", "limit": f"<= {LIMITS['max_rail_droop_V']*1e3:.0f} mV", "pass": droop_V <= LIMITS["max_rail_droop_V"]})

        # Test 5: 50-Corner Monte Carlo (Film Cap +/-5%, Resistor +/-1%, Piezo +/-20%)
        rng = random.Random(42)
        peaks, rds = [], []
        for k in range(50):
            dat = td / f"mc_{k}.dat"
            d = run_spice(
                spec,
                make_ch_netlist(
                    dat,
                    c_blk=C_BLK_NOM * rng.uniform(0.95, 1.05),
                    r_dmp=R_DMP_NOM * rng.uniform(0.99, 1.01),
                    c0=BVD_C0 * rng.uniform(0.80, 1.20),
                    rm=BVD_RM * rng.uniform(0.80, 1.25),
                    lm=BVD_LM * rng.uniform(0.95, 1.05),
                    t_step="2u",
                ),
                dat,
            )
            t, v_ld = d[:, 0], d[:, 1]
            vp = float(np.max(np.abs(v_ld)))
            peaks.append(round(vp, 3))
            p_idx = np.where(t >= 200e-6)[0]
            abv = np.where(np.abs(v_ld[p_idx]) > 0.05 * vp)[0]
            rds.append(round(float((t[p_idx[abv[-1]]] - 200e-6) * 1e6), 1) if len(abv) else 0.0)

        sim["tests"]["monte_carlo"] = {"all_v_peaks": peaks, "all_ringdowns_us": rds}

    # Layer 4: MCP6002 AFE Analytical Bandwidth Check at 40 kHz
    afe_gain = 100e3 / 10e3
    afe_f3db_kHz = 1000.0 / (1.0 + afe_gain)
    afe_mag_40k = afe_gain / math.sqrt(1.0 + (40.0 / afe_f3db_kHz) ** 2)
    afe_phase_deg = -math.degrees(math.atan(40.0 / afe_f3db_kHz))
    sim["checks"].append({"name": "MCP6002 AFE Gain @ 40 kHz", "measured": f"{afe_mag_40k:.2f} V/V ({afe_phase_deg:.1f} deg)", "limit": f"f_-3dB = {afe_f3db_kHz:.1f} kHz", "pass": afe_f3db_kHz > 80.0})

    (RES_DIR / "sim_results.json").write_text(json.dumps(sim, indent=2), encoding="utf-8")
    print("[2/4 SPICE] Scorecard:")
    for c in sim["checks"]:
        print(f"      [{'PASS' if c['pass'] else 'FAIL'}] {c['name']:28s} : {c['measured']} (Limit: {c['limit']})")
    print(f"[3/4 MC   ] 50 Corners -> V_peak: {min(peaks)}..{max(peaks)} V | Ringdown: {min(rds)}..{max(rds)} us")

    # Build Interactive Digital Twin HTML
    payload = json.dumps({"sim": sim, "audit": audit})
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1.0"/>
<title>Phonic Aegis v4.1 — Hardware Verification Digital Twin</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;padding:24px}}
.wrap{{max-width:1120px;margin:0 auto}} .sub{{color:#94a3b8;margin-bottom:20px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin-bottom:20px}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:10px;padding:14px}}
.badge{{padding:2px 8px;border-radius:999px;font-size:.75rem;font-weight:700}}
.pass{{background:#064e3b;color:#34d399}} .fail{{background:#7f1d1d;color:#f87171}}
.panel{{background:#1e293b;border:1px solid #334155;border-radius:10px;padding:16px;margin-bottom:18px}}
button{{background:#1e293b;color:#e2e8f0;border:1px solid #475569;padding:9px 13px;border-radius:8px;cursor:pointer;font-weight:600;margin:0 8px 12px 0}}
button.active{{background:#2563eb;border-color:#3b82f6;color:#fff}}
.metrics{{font-family:monospace;color:#cbd5e1;margin-bottom:10px;display:flex;flex-wrap:wrap;gap:18px}}
</style></head><body><div class="wrap">
<h1>Phonic Aegis v4.1 — Hardware Verification Digital Twin</h1>
<div class="sub">4x8 TCT40-16T Array (32 Transducers) | 1 uF Film C_BLK + 82 R R_DMP | MCP6002 AFE | ngspice BVD Physics</div>
<div class="grid" id="cards"></div>
<div class="panel"><div id="btns"></div><div class="metrics" id="mets"></div><div id="plot1" style="height:410px"></div></div>
<div class="panel"><h3 style="margin-top:0">Monte Carlo Tolerance Sweep (50 Corners)</h3><div id="plot2" style="height:320px"></div></div>
</div><script>
const D={payload};
const checks=[{{name:"Netlist KCL Topology",measured:`${{D.audit.component_count}} parts (${{D.audit.floating_passives.length}} open)`,limit:"0 floating passives",pass:D.audit.status==="PASS"}},...D.sim.checks];
checks.forEach(c=>document.getElementById("cards").innerHTML+=`<div class="card"><div style="display:flex;justify-content:space-between;margin-bottom:6px"><strong>${{c.name}}</strong><span class="badge ${{c.pass?'pass':'fail'}}">${{c.pass?'PASS':'FAIL'}}</span></div><div style="font-size:1.15rem;font-weight:700">${{c.measured}}</div><div style="font-size:.8rem;color:#94a3b8;margin-top:4px">Spec: ${{c.limit}}</div></div>`);
const scs=[["nominal","Nominal 40 kHz Burst"],["fault_stuck_drv","Fault: Stuck Driver (C_BLK OK)"],["fault_shorted_cblk","Fault: Shorted C_BLK"],["rail_8ch","32-TCT Simultaneous Rail Droop"]];
function show(k){{
  document.querySelectorAll("#btns button").forEach(b=>b.classList.toggle("active",b.dataset.k===k));
  const s=D.sim.tests[k];
  document.getElementById("mets").innerHTML=Object.entries(s.metrics).map(([a,b])=>`<span><b>${{a}}:</b> ${{b}}</span>`).join("");
  const tr=k==="rail_8ch"?[{{x:s.t_us,y:s.v_rail_V,name:"V_rail (V)",line:{{color:"#38bdf8"}}}},{{x:s.t_us,y:s.v_load_V,name:"CH0 TCT Bank (V)",yaxis:"y2",line:{{color:"#f59e0b"}}}}]:[{{x:s.t_us,y:s.v_load_V,name:"TCT Bank Voltage (V)",line:{{color:"#38bdf8"}}}},{{x:s.t_us,y:s.i_load_mA,name:"Bank Current (mA)",yaxis:"y2",line:{{color:"#f472b6"}}}}];
  Plotly.newPlot("plot1",tr,{{title:s.label,paper_bgcolor:"#1e293b",plot_bgcolor:"#0f172a",font:{{color:"#e2e8f0"}},xaxis:{{title:"Time (us)",gridcolor:"#334155"}},yaxis:{{title:"Voltage (V)",gridcolor:"#334155"}},yaxis2:{{title:k==="rail_8ch"?"Load (V)":"Current (mA)",overlaying:"y",side:"right",showgrid:false}},legend:{{orientation:"h",y:-0.2}}}},{{responsive:true}});
}}
scs.forEach(([k,t])=>{{const b=document.createElement("button");b.textContent=t;b.dataset.k=k;b.onclick=()=>show(k);document.getElementById("btns").appendChild(b);}});
show("nominal");
const mc=D.sim.tests.monte_carlo;
Plotly.newPlot("plot2",[{{x:mc.all_v_peaks,y:mc.all_ringdowns_us,mode:"markers",marker:{{size:10,color:"#34d399"}}}}],{{paper_bgcolor:"#1e293b",plot_bgcolor:"#0f172a",font:{{color:"#e2e8f0"}},xaxis:{{title:"Peak Transducer Voltage (V)",gridcolor:"#334155"}},yaxis:{{title:"5% Ringdown Settling (us)",gridcolor:"#334155"}}}},{{responsive:true}});
</script></body></html>"""
    out_html = DOCS_DIR / "digital-twin.html"
    out_html.write_text(html, encoding="utf-8")
    print(f"[4/4 UI   ] Generated interactive Digital Twin -> {out_html}")


if __name__ == "__main__":
    run_all()