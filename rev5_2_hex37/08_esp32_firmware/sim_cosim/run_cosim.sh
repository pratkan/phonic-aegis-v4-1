#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYR_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
BUILD_ROOT="/tmp/pa_hex37_cosim_build"
LINK_PYR="$BUILD_ROOT/pyr"

rm -rf "$BUILD_ROOT"
mkdir -p "$BUILD_ROOT/obj_dir"
ln -sfn "$PYR_DIR" "$LINK_PYR"

echo "=== [1. BUILD VERILATOR C-TO-VERILOG CO-SIM IN /tmp] ==="
verilator --cc --exe --build -j 4 -Wall -Wno-DECLFILENAME \
  --top-module phonic_aegis_hex91_spi_top \
  --Mdir "$BUILD_ROOT/obj_dir" \
  -CFLAGS "-O2 -I$LINK_PYR/08_esp32_firmware/components/phonic_aegis_core/include" \
  "$LINK_PYR/01_rtl_fpga_locked/phonic_aegis_hex91_core.sv" \
  "$LINK_PYR/01_rtl_fpga_locked/phonic_aegis_hex91_spi_top.sv" \
  "$LINK_PYR/08_esp32_firmware/components/phonic_aegis_core/src/pa_core.c" \
  "$LINK_PYR/08_esp32_firmware/sim_cosim/tb_cosim_hex37.cpp"

echo "=== [2. RUN BIT-EXACT C-TO-VERILOG CO-SIM GATES C1..C7] ==="
"$BUILD_ROOT/obj_dir/Vphonic_aegis_hex91_spi_top"
