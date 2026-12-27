#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <string>
#include <vector>
#include "verilated.h"
#include "Vphonic_aegis_hex91_spi_top.h"

static constexpr int N_CH = 91, PERIOD = 2500, HALF = 1250, D_NOM = 833, BIN_T = 5;
static constexpr double PI = 3.14159265358979323846;
struct Edge { double t; int v; };
static inline int bit91(const VlWide<3>& b, int i) { return (b[i >> 5] >> (i & 31)) & 1; }

struct Sim {
    Vphonic_aegis_hex91_spi_top dut;
    int64_t cyc = 0, rec0 = 0, ch_cycs = 0, shoot = 0, min_dt = 999999;
    bool rec = false;
    int max_sim = 0, pp[N_CH] = {0}, pn[N_CH] = {0};
    int64_t lpf[N_CH], lnf[N_CH];
    std::vector<Edge> p45, n45, p0, n0;
    std::vector<double> pdn = std::vector<double>(100000, 0.0);

    Sim() { std::fill(lpf, lpf + N_CH, -100000); std::fill(lnf, lnf + N_CH, -100000); }

    void inspect() {
        int simul = 0;
        int64_t rel = cyc - rec0;
        int bin = (rec && rel >= 0) ? (int)(rel / BIN_T) : -1;
        for (int i = 0; i < N_CH; ++i) {
            int p = bit91(dut.pwm_p, i), n = bit91(dut.pwm_n, i);
            if (rec) {
                ch_cycs++;
                if (p && n) shoot++;
                if (!pp[i] && p && lnf[i] >= 0) min_dt = std::min(min_dt, cyc - lnf[i]);
                if (!pn[i] && n && lpf[i] >= 0) min_dt = std::min(min_dt, cyc - lpf[i]);
                if (pp[i] && !p) lpf[i] = cyc;
                if (pn[i] && !n) lnf[i] = cyc;
                int rose = ((!pp[i] && p) ? 1 : 0) + ((!pn[i] && n) ? 1 : 0);
                simul += rose;
                if (i != 45 && i != 0 && bin >= 0 && bin + 3 < (int)pdn.size()) {
                    if (rose) { pdn[bin] += rose * 0.48; pdn[bin + 1] += rose * 0.12; pdn[bin + 2] += rose * 0.012; }
                    if (p || n) pdn[bin] += 0.0095 / BIN_T;
                }
                if (rel >= 0) {
                    double ts = rel * 1e-8;
                    if (i == 45) {
                        if (p45.empty() || p != p45.back().v) p45.push_back({ts, p});
                        if (n45.empty() || n != n45.back().v) n45.push_back({ts, n});
                    } else if (i == 0) {
                        if (p0.empty() || p != p0.back().v) p0.push_back({ts, p});
                        if (n0.empty() || n != n0.back().v) n0.push_back({ts, n});
                    }
                }
            }
            pp[i] = p; pn[i] = n;
        }
        if (rec && simul > max_sim) max_sim = simul;
    }

    void tick(int n = 1) {
        for (int k = 0; k < n; ++k) { dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval(); inspect(); cyc++; }
    }
    void halt_step(int n = 1) {
        dut.clk = 0;
        for (int k = 0; k < n; ++k) { dut.eval(); inspect(); cyc++; }
    }

    uint32_t spi(bool wr, uint16_t addr, uint32_t wdata) {
        uint64_t fr = ((uint64_t)wr << 47) | ((uint64_t)(addr & 0xFFF) << 32) | wdata;
        dut.spi_cs_n = 0; dut.spi_sclk = 0; tick(4);
        uint32_t rd = 0;
        for (int b = 47; b >= 0; --b) {
            dut.spi_mosi = (fr >> b) & 1; dut.spi_sclk = 0; tick(5);
            if (b < 32) rd = (rd << 1) | (dut.spi_miso & 1);
            dut.spi_sclk = 1; tick(5);
        }
        dut.spi_sclk = 0; tick(4); dut.spi_cs_n = 1; tick(4);
        return rd;
    }

    static void dump_pwl(const std::string& fn, const char* nm, const char* nd, const std::vector<Edge>& ev, double tend) {
        std::ofstream f(fn);
        f << nm << " " << nd << " 0 PWL(\n";
        double lt = -1.0; int lv = 0;
        for (size_t i = 0; i < ev.size(); ++i) {
            double v = ev[i].v ? 3.3 : 0.0;
            if (i == 0) { f << "+ 0 " << v << "\n"; lt = 0.0; lv = ev[i].v; }
            else {
                double tp = std::max(lt + 1e-10, ev[i].t), tq = tp + 4e-9;
                f << "+ " << tp << " " << (lv ? 3.3 : 0.0) << "\n+ " << tq << " " << v << "\n";
                lt = tq; lv = ev[i].v;
            }
        }
        f << "+ " << tend << " " << (lv ? 3.3 : 0.0) << ")\n";
    }
};

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    std::string out = (argc > 1) ? argv[1] : "/tmp/pa_tier2_vbuild";
    Sim s;
    s.dut.rst_n = 0; s.dut.en_gate_in = 0; s.dut.fault_in = 0; s.dut.pll_lock = 0;
    s.dut.spi_cs_n = 1; s.dut.spi_sclk = 0; s.dut.spi_mosi = 0; s.tick(20);
    s.dut.rst_n = 1; s.dut.en_gate_in = 1; s.dut.pll_lock = 1; s.tick(20);

    int idx = 0, d45 = 0, d0 = 0;
    double s15 = std::sin(15.0 * PI / 180.0);
    for (int q = -5; q <= 5; ++q)
        for (int r = -5; r <= 5; ++r)
            if (std::abs(q + r) <= 5) {
                int dt = (int)std::llround((0.0102 * (q + 0.5 * r) * s15 / 343.8) * 1e8);
                dt = ((dt % PERIOD) + PERIOD) % PERIOD;
                if (idx == 45) d45 = dt;
                if (idx == 0)  d0 = dt;
                s.spi(true, (uint16_t)(0x100 + 4 * idx), (1024u << 16) | (uint32_t)(dt & 0xFFF));
                idx++;
            }

    s.spi(true, 0x008, 2); s.spi(true, 0x00C, D_NOM); s.spi(true, 0x000, 3);
    s.tick(2600);
    uint32_t st = s.spi(false, 0x004, 0);
    bool armed = (st & 1) != 0;

    s.rec = true; s.rec0 = s.cyc;
    s.tick(48 * PERIOD); // 0.0 .. 1.2 ms steady state

    double a1m = (4.0 / PI) * std::sin(0.5 * PI * ((double)D_NOM / HALF));
    double e2m = a1m * a1m, err = 0.0;
    for (int fr = 0; fr < 120; ++fr) { // 1.2 .. 4.2 ms live 40 kSPS DSM1 SPI stream
        int64_t f0 = s.cyc;
        double x = std::sin(2.0 * PI * 1000.0 * (fr / 40000.0));
        double u = std::min(e2m, std::max(0.0, e2m * 0.5 * (1.0 + 0.80 * x) + err));
        double d = (2.0 / PI) * std::asin(std::min(1.0, std::max(0.0, std::sqrt(u) * PI / 4.0)));
        int gd = std::min(D_NOM, std::max(0, (int)std::llround(d * HALF)));
        double a1r = (4.0 / PI) * std::sin(0.5 * PI * ((double)gd / HALF));
        err = u - a1r * a1r;
        s.spi(true, 0x00C, (uint32_t)gd); s.spi(true, 0x000, 1);
        int64_t el = s.cyc - f0;
        if (el < PERIOD) s.tick((int)(PERIOD - el));
    }

    s.tick(4 * PERIOD); // 4.2 .. 4.3 ms
    int64_t krel = s.cyc - s.rec0;
    s.dut.clk = 0; s.dut.en_gate_in = 0; s.dut.eval();
    int knz = 0;
    for (int i = 0; i < N_CH; ++i) if (bit91(s.dut.pwm_p, i) || bit91(s.dut.pwm_n, i)) knz++;
    int ksafe = s.dut.hw_safe_n_out, karm = s.dut.armed_out;
    s.halt_step(20 * PERIOD); // 4.3 .. 4.8 ms clock-stopped ring-down

    double tend = (s.cyc - s.rec0) * 1e-8;
    int nbins = (int)((s.cyc - s.rec0) / BIN_T);
    Sim::dump_pwl(out + "/pwl_ch45_p.inc", "V_p45", "pwm_p45", s.p45, tend);
    Sim::dump_pwl(out + "/pwl_ch45_n.inc", "V_n45", "pwm_n45", s.n45, tend);
    Sim::dump_pwl(out + "/pwl_ch0_p.inc",  "V_p0",  "pwm_p0",  s.p0,  tend);
    Sim::dump_pwl(out + "/pwl_ch0_n.inc",  "V_n0",  "pwm_n0",  s.n0,  tend);
    {
        std::ofstream pf(out + "/pwl_pdn_89ch.inc");
        pf << "I_arr89 vdd_bus 0 PWL(\n";
        double pi = -1.0;
        for (int b = 0; b < nbins; ++b) {
            if (b == 0 || b == nbins - 1 || std::abs(s.pdn[b] - pi) > 0.04) {
                pf << "+ " << (b * BIN_T * 1e-8) << " " << s.pdn[b] << "\n"; pi = s.pdn[b];
            }
        }
        pf << "+ " << tend << " 0)\n";
    }
    std::ofstream jf(out + "/verilator_metrics.json");
    jf << "{\"status_hex\":\"0x" << std::hex << st << std::dec << "\",\"armed\":" << (armed ? "true" : "false")
       << ",\"mode_act\":" << ((st >> 12) & 7) << ",\"d45\":" << d45 << ",\"d0\":" << d0
       << ",\"ch_cycles\":" << s.ch_cycs << ",\"shoot_errs\":" << s.shoot << ",\"min_dt_ns\":" << (s.min_dt * 10)
       << ",\"max_simul\":" << s.max_sim << ",\"kill_ms\":" << (krel * 1e-5) << ",\"kill_nz\":" << knz
       << ",\"hw_safe_after\":" << ksafe << ",\"armed_after\":" << karm << "}\n";
    std::printf("VERILATOR_COSIM_OK: ch_cycles=%lld shoot=%lld min_dt=%lldns max_simul=%d/91 kill_nz=%d\n",
                (long long)s.ch_cycs, (long long)s.shoot, (long long)(s.min_dt * 10), s.max_sim, knz);
    return (s.shoot == 0 && knz == 0 && armed) ? 0 : 1;
}
