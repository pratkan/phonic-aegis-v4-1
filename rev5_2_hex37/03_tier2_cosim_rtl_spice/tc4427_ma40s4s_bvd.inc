** Phonic Aegis v5.2 -- Tier 2 Analog Subcircuit Library (ngspice-42)
** 1x TC4427 Dual Driver (3-Level BTL) + 10mm Murata MA40S4S BVD + 10k pull-downs
.model SW_TC_HI sw(vt=1.80 vh=0.05 ron=7.0 roff=10meg)
.model SW_TC_LO sw(vt=-1.40 vh=0.05 ron=7.0 roff=10meg)

.subckt TC4427_BTL in_p in_n out_p out_n vdd gnd
  R_pd_p in_p gnd 10k
  R_pd_n in_n gnd 10k
  R_in_p in_p gp_int 100
  C_in_p gp_int gnd 120p
  R_in_n in_n gn_int 100
  C_in_n gn_int gnd 120p
  S_hp vdd out_p gp_int gnd SW_TC_HI
  S_lp out_p gnd gnd gp_int SW_TC_LO
  S_hn vdd out_n gn_int gnd SW_TC_HI
  S_ln out_n gnd gnd gn_int SW_TC_LO
  C_out_p out_p gnd 25p
  C_out_n out_n gnd 25p
.ends TC4427_BTL

.subckt MA40S4S_BVD p n
  C0 p n 2.55n
  V_msense p m0 0
  Rm m0 m1 1000
  Lm m1 m2 45m
  Cm m2 n 351.8p
.ends MA40S4S_BVD
