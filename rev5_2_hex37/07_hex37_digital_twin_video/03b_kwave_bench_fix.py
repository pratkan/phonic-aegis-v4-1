#!/usr/bin/env python3
"""Inspect kwave 0.6.2 kSource.validate and run 10-step 3D CPU Westervelt bench."""
import inspect
import time
import numpy as np
from kwave.kgrid import kWaveGrid
from kwave.kmedium import kWaveMedium
from kwave.ksensor import kSensor
from kwave.ksource import kSource
from kwave.kspaceFirstOrder3D import kspaceFirstOrder3D
from kwave.options.simulation_options import SimulationOptions
from kwave.options.simulation_execution_options import SimulationExecutionOptions

print("=== [kwave 0.6.2 kSource.validate] ===")
for ln, txt in enumerate(inspect.getsource(kSource.validate).splitlines(), 1):
    if ln <= 45:
        print(f"  {ln:02d}: {txt}")

Nx, Ny, Nz = 96, 96, 160
dx = 1.5e-3
Nt, dt = 10, 0.6e-6
kgrid = kWaveGrid([Nx, Ny, Nz], [dx, dx, dx])
kgrid.setTime(Nt, dt)

medium = kWaveMedium(sound_speed=343.8, density=1.204, BonA=0.4, alpha_coeff=8.1875, alpha_power=2.0)

u_mask = np.zeros((Nx, Ny, Nz), dtype=bool)
u_mask[46:51, 46:51, 12] = True
n_src = int(u_mask.sum())
source = kSource()
source.u_mode = "additive"  # zeros on ux/uy add exactly 0 forcing -> physically identical to uz-only
source.u_mask = u_mask
source.ux = np.zeros((n_src, Nt), dtype=np.float32)
source.uy = np.zeros((n_src, Nt), dtype=np.float32)
source.uz = np.full((n_src, Nt), 0.1, dtype=np.float32)

s_mask = np.zeros((Nx, Ny, Nz), dtype=bool)
s_mask[:, Ny // 2, :] = True
sensor = kSensor(mask=s_mask)
sensor.record = ["p"]

sim_opts = SimulationOptions(pml_size=10, data_cast="single", save_to_disk=True)
exec_opts = SimulationExecutionOptions(is_gpu_simulation=False, num_threads=8, show_sim_log=False, delete_data=True)

t0 = time.perf_counter()
res = kspaceFirstOrder3D(kgrid, source, sensor, medium, sim_opts, exec_opts)
elapsed = time.perf_counter() - t0
p = res["p"]
print(f"=== KWAVE_BENCH_OK ===")
print(f"wall={elapsed:.2f} s ({elapsed/Nt:.3f} s/step incl. startup) | p.shape={p.shape} | dtype={p.dtype} | finite={bool(np.isfinite(p).all())} | max|p|={float(np.max(np.abs(p))):.3f} Pa")
print(f"Projected 450 steps (270 us Regime A) <= {elapsed/Nt*450/60:.1f} min | 1084 steps (650 us full) <= {elapsed/Nt*1084/60:.1f} min")
