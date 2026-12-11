# Rev.5 Y2 is 40 MHz. This is distinct from the PS 50 MHz crystal.
# The top uses mmcm_adv_inst directly; the unused clock-wizard XDC does not
# constrain TCXO_CLK. Vivado derives the related 40/100/200 MHz outputs.
create_clock -name tcxo_clk -period 25.000 [get_ports TCXO_CLK]

# PPS/10 MHz reference is asynchronous sampled data, not a fabric clock.
# Only the arrival at the first synchronizer D pin is asynchronous. The four
# ASYNC_REG FFs and all same-MMCM 40 -> 200 MHz paths remain timed.
set_false_path -from [get_ports PPS_EXT_IN] \
               -to [get_pins {ref_pll/refsmp_reg[0]/D}]
