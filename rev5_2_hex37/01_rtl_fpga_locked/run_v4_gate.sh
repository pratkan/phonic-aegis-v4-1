#!/usr/bin/env bash
set -euo pipefail

mkdir -p build verification/results

echo "=== [1] Icarus Core + SPI Regressions (v4) ==="
iverilog -g2012 -Wall -o build/sim_hex91_v4.vvp rtl/phonic_aegis_hex91_core.sv tb/tb_phonic_aegis_hex91.sv
vvp build/sim_hex91_v4.vvp
iverilog -g2012 -Wall -o build/sim_hex91_spi_v4.vvp rtl/phonic_aegis_hex91_core.sv rtl/phonic_aegis_hex91_spi_top.sv tb/tb_phonic_aegis_hex91_spi.sv
vvp build/sim_hex91_spi_v4.vvp

echo "=== [2] Verilator 5.020 Strict Lint (v4) ==="
verilator --lint-only -Wall -Wno-DECLFILENAME --top-module phonic_aegis_hex91_spi_top \
  rtl/phonic_aegis_hex91_core.sv rtl/phonic_aegis_hex91_spi_top.sv
echo "VERILATOR_V4_CLEAN"

echo "=== [3] Yosys ECP5 JSON Synthesis (v4) ==="
yosys -l verification/results/rev51_ecp5_v4_synth.log \
  -p "read_verilog -sv rtl/phonic_aegis_hex91_core.sv rtl/phonic_aegis_hex91_spi_top.sv; synth_ecp5 -nowidelut -top phonic_aegis_hex91_spi_top; opt_merge -share_all t:LUT4; opt_clean; write_json build/phonic_aegis_hex91_spi_top_v4.json; stat" > /dev/null 2>&1
grep -E "Warnings:|DP16KD|TRELLIS_DPR16X4|CCU2C|LUT4|MULT18X18D|PFUMX|L6MUX21|TRELLIS_FF|Found and reported" verification/results/rev51_ecp5_v4_synth.log | tail -n 12

echo "=== [4] nextpnr-ecp5 Place & Route (LFE5U-45F CABGA381, Speed -6, 100 MHz) ==="
nextpnr-ecp5 --45k --package CABGA381 --speed 6 --freq 100 \
  --json build/phonic_aegis_hex91_spi_top_v4.json \
  --lpf constraints/phonic_aegis_v5_1_lfe5u45f_bg381.lpf \
  --textcfg build/phonic_aegis_hex91_spi_top_v4.config \
  --report verification/results/rev51_ecp5_v4_pnr_report.json \
  --log verification/results/rev51_ecp5_v4_pnr.log

echo "=== [5] Timing & Bitstream Pack ==="
grep -E "Device utilisation:|TRELLIS_COMB|TRELLIS_FF|TRELLIS_RAMW|DP16KD|MULT18X18D|TRELLIS_IO|Max frequency for clock|Critical path|Info: Max delay" verification/results/rev51_ecp5_v4_pnr.log | tail -n 25
ecppack --compress build/phonic_aegis_hex91_spi_top_v4.config build/phonic_aegis_hex91_spi_top_v4.bit
ls -lh build/phonic_aegis_hex91_spi_top_v4.bit
