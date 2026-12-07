#!/usr/bin/env python3
import os
from skidl import *

os.environ.setdefault("KICAD8_SYMBOL_DIR", "/usr/share/kicad/symbols")
os.environ.setdefault("KICAD8_FOOTPRINT_DIR", "/usr/share/kicad/footprints")
set_default_tool(KICAD8)

gnd = Net("GND")
v12 = Net("PWR_12V")
v5  = Net("PWR_5V")
v33 = Net("PWR_3V3")
gnd.drive = POWER
v12.drive = POWER
v5.drive  = POWER
v33.drive = POWER

R_0805 = Part("Device", "R", footprint="Resistor_SMD:R_0805_2012Metric", dest=TEMPLATE)
C_0805 = Part("Device", "C", footprint="Capacitor_SMD:C_0805_2012Metric", dest=TEMPLATE)
L_THT  = Part("Device", "L", footprint="Inductor_THT:L_Toroid_Vertical_L14.0mm_W7.0mm_P5.08mm", dest=TEMPLATE)
C_FILM = Part("Device", "C", footprint="Capacitor_THT:C_Rect_L7.2mm_W3.5mm_P5.00mm_FKS2_FKP2_MKS2_MKP2", dest=TEMPLATE)

def add_decoupling(v_rail, gnd_rail, tag):
    c_bulk = C_0805(value="10uF", ref=f"CB_{tag}")
    c_hf   = C_0805(value="100nF", ref=f"CH_{tag}")
    c_bulk[1] += v_rail; c_bulk[2] += gnd_rail
    c_hf[1]   += v_rail; c_hf[2]   += gnd_rail

j_pwr = Part("Connector", "Barrel_Jack", ref="J_PWR",
             footprint="Connector_BarrelJack:BarrelJack_Horizontal")
j_pwr[1] += v12
j_pwr[2] += gnd

u_buck = Part("Connector_Generic", "Conn_01x04", ref="U_BUCK",
              footprint="Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical")
u_buck[1] += v12; u_buck[2] += gnd; u_buck[3] += v5; u_buck[4] += gnd
add_decoupling(v12, gnd, "PWR12")
add_decoupling(v5, gnd, "PWR5")

j_mcu_l = Part("Connector_Generic", "Conn_01x22", ref="J_MCU_L",
               footprint="Connector_PinSocket_2.54mm:PinSocket_1x22_P2.54mm_Vertical")
j_mcu_r = Part("Connector_Generic", "Conn_01x22", ref="J_MCU_R",
               footprint="Connector_PinSocket_2.54mm:PinSocket_1x22_P2.54mm_Vertical")

j_mcu_l[1] += v33
j_mcu_l[3] += v5
j_mcu_l[22] += gnd; j_mcu_r[1] += gnd; j_mcu_r[22] += gnd
add_decoupling(v33, gnd, "MCU33")

i2s_mclk = Net("I2S_MCLK")
i2s_bclk = Net("I2S_BCLK")
i2s_lrck = Net("I2S_LRCK")
i2s_din  = Net("I2S_DIN")
i2s_dout = Net("I2S_DOUT")
i2c_sda  = Net("I2C_SDA")
i2c_scl  = Net("I2C_SCL")
veto_int = Net("VETO_INT")
amp_sd   = Net("AMP_SD")
pwm_nets = [Net(f"PWM_CH{i}") for i in range(8)]

j_mcu_l[4]  += i2s_mclk
j_mcu_l[5]  += i2s_bclk
j_mcu_l[6]  += i2s_lrck
j_mcu_l[7]  += i2s_din
j_mcu_l[8]  += i2s_dout
j_mcu_l[9]  += pwm_nets[5]
j_mcu_l[10] += pwm_nets[6]
j_mcu_l[11] += pwm_nets[7]
j_mcu_l[12] += i2c_sda

j_mcu_r[9]  += veto_int
j_mcu_r[10] += i2c_scl
j_mcu_r[11] += pwm_nets[0]
j_mcu_r[12] += pwm_nets[1]
j_mcu_r[13] += pwm_nets[2]
j_mcu_r[14] += pwm_nets[3]
j_mcu_r[15] += pwm_nets[4]
j_mcu_r[16] += amp_sd

mclk_t, bclk_t, lrck_t = Net("I2S_MCLK_T"), Net("I2S_BCLK_T"), Net("I2S_LRCK_T")
for src, dst, tag in [(i2s_mclk, mclk_t, "MCLK"), (i2s_bclk, bclk_t, "BCLK"), (i2s_lrck, lrck_t, "LRCK")]:
    r_ser = R_0805(value="33", ref=f"R_{tag}")
    r_ser[1] += src; r_ser[2] += dst

j_piezo = Part("Connector_Generic", "Conn_01x04", ref="J_PIEZO",
               footprint="Connector_JST:JST_XH_B4B-XH-A_1x04_P2.50mm_Vertical")
u_afe = Part("Amplifier_Operational", "MCP6002-xSN", ref="U_AFE",
             footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
u_afe[8] += v33; u_afe[4] += gnd
add_decoupling(v33, gnd, "AFE")

vref_mid = Net("VREF_1V65")
r_b1, r_b2 = R_0805(value="100k", ref="R_B1"), R_0805(value="100k", ref="R_B2")
r_b1[1] += v33; r_b1[2] += u_afe[5]; r_b2[1] += u_afe[5]; r_b2[2] += gnd
u_afe[6] += vref_mid; u_afe[7] += vref_mid

piezo_thy_ac, piezo_str_ac, cmrr_out = Net("THY_AC"), Net("STR_AC"), Net("CMRR_OUT")
c_hp1, c_hp2 = C_0805(value="100nF", ref="C_HP1"), C_0805(value="100nF", ref="C_HP2")
c_hp1[1] += j_piezo[1]; c_hp1[2] += piezo_thy_ac
c_hp2[1] += j_piezo[3]; c_hp2[2] += piezo_str_ac
j_piezo[2] += gnd; j_piezo[4] += gnd

r_in1, r_in2 = R_0805(value="10k 1%", ref="R_IN1"), R_0805(value="10k 1%", ref="R_IN2")
r_fb1, r_fb2 = R_0805(value="100k 1%", ref="R_FB1"), R_0805(value="100k 1%", ref="R_FB2")
r_in1[1] += piezo_thy_ac; r_in1[2] += u_afe[3]
r_fb1[1] += u_afe[3];     r_fb1[2] += vref_mid
r_in2[1] += piezo_str_ac; r_in2[2] += u_afe[2]
r_fb2[1] += u_afe[2];     r_fb2[2] += cmrr_out
u_afe[1] += cmrr_out

u_adc = Part("Connector_Generic", "Conn_01x10", ref="U_PCM1808",
             footprint="Connector_PinSocket_2.54mm:PinSocket_1x10_P2.54mm_Vertical")
u_adc[1] += v5; u_adc[2] += v33; u_adc[3] += gnd; u_adc[5] += cmrr_out
u_adc[6] += mclk_t; u_adc[7] += bclk_t; u_adc[8] += lrck_t; u_adc[9] += i2s_din; u_adc[10] += gnd

j_amb = Part("Connector_Generic", "Conn_01x02", ref="J_AMB_MIC",
             footprint="Connector_JST:JST_XH_B2B-XH-A_1x02_P2.50mm_Vertical")
j_amb[1] += u_adc[4]; j_amb[2] += gnd

u_dac = Part("Connector_Generic", "Conn_01x07", ref="U_MAX98357A",
             footprint="Connector_PinSocket_2.54mm:PinSocket_1x07_P2.54mm_Vertical")
u_dac[1] += lrck_t; u_dac[2] += bclk_t; u_dac[3] += i2s_dout
u_dac[5] += amp_sd; u_dac[6] += gnd;    u_dac[7] += v5

u_bme = Part("Connector_Generic", "Conn_01x04", ref="U_BME680",
             footprint="Connector_PinSocket_2.54mm:PinSocket_1x04_P2.54mm_Vertical")
u_bme[1] += v33; u_bme[2] += gnd; u_bme[3] += i2c_scl; u_bme[4] += i2c_sda
r_pu1, r_pu2 = R_0805(value="4.7k", ref="R_PU1"), R_0805(value="4.7k", ref="R_PU2")
r_pu1[1] += v33; r_pu1[2] += i2c_sda; r_pu2[1] += v33; r_pu2[2] += i2c_scl

tct_template = Part("Connector_Generic", "Conn_01x02",
                    footprint="Aegis_Custom:TCT40-16T",
                    dest=TEMPLATE)

for drv_idx in range(4):
    drv = Part("Connector_Generic", "Conn_01x08", ref=f"U_DRV{drv_idx+1}",
               footprint="Package_DIP:DIP-8_W7.62mm_Socket")
    drv[6] += v12; drv[3] += gnd
    add_decoupling(v12, gnd, f"DRV{drv_idx+1}")

    for sub in range(2):
        ch = drv_idx * 2 + sub
        in_pin, out_pin = (2, 7) if sub == 0 else (4, 5)

        r_g = R_0805(value="22", ref=f"R_PWM{ch}")
        r_g[1] += pwm_nets[ch]; r_g[2] += drv[in_pin]

        n_blk = Net(f"LC_BLK_{ch}")
        n_dmp = Net(f"LC_DMP_{ch}")
        n_hv  = Net(f"HV_40KHZ_CH{ch}")

        c_blk = C_FILM(value="1uF 100V", ref=f"C_BLK{ch}")
        r_dmp = R_0805(value="82", ref=f"R_DMP{ch}")
        l_res = L_THT(value="1.65mH", ref=f"L_RES{ch}")

        c_blk[1] += drv[out_pin]; c_blk[2] += n_blk
        r_dmp[1] += n_blk;        r_dmp[2] += n_dmp
        l_res[1] += n_dmp;        l_res[2] += n_hv

        for t in range(4):
            u_num = ch * 4 + t + 1
            piezo = tct_template(value="TCT40-16T", ref=f"TCT{u_num}")
            piezo[1] += n_hv
            piezo[2] += gnd

ERC()
generate_netlist(file_="aegis.net")
print("SUCCESS: Generated aegis.net cleanly.")