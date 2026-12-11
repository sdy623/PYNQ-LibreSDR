# Run in a new directory; this checks PS7 propagation, not board boot.
if {[version -short] ne "2022.2"} {error "Vivado 2022.2 required"}
if {$argc != 1} {error "Pass the prepared PS7 source Tcl"}
create_project ps7_probe project -part xc7z020clg400-2
create_bd_design probe
create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 sys_ps7
set ps [get_bd_cells sys_ps7]
set input [open [lindex $argv 0] r]
foreach line [split [read $input] "\n"] {
    if {[string match {ad_ip_parameter sys_ps7 CONFIG.PCW*} $line]} {
        if {[llength $line] != 4} {error "Unexpected parameter statement"}
        set_property [lindex $line 2] [lindex $line 3] $ps
    }
}
close $input
make_bd_intf_pins_external [get_bd_intf_pins sys_ps7/DDR]
make_bd_intf_pins_external [get_bd_intf_pins sys_ps7/FIXED_IO]
foreach pin [get_bd_pins -of_objects $ps -filter {DIR == I && TYPE == clk}] {
    connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0] $pin
}
validate_bd_design
save_bd_design
generate_target all [get_files */probe.bd]
set report [open ps7-properties.tsv w]
foreach prop [lsort [list_property $ps]] {
    if {[string match CONFIG.PCW* $prop]} {puts $report "$prop\t[get_property $prop $ps]"}
}
close $report
foreach {key expected} {
    PCW_CRYSTAL_PERIPHERAL_FREQMHZ 50
    PCW_PRESET_BANK0_VOLTAGE {LVCMOS 3.3V}
    PCW_PRESET_BANK1_VOLTAGE {LVCMOS 2.5V}
    PCW_ENET0_RESET_IO {MIO 46}
    PCW_PACKAGE_NAME clg400
    PCW_UART0_UART0_IO {MIO 14 .. 15}
} {
    if {[get_property CONFIG.$key $ps] ne $expected} {error "Effective PS7 mismatch: $key"}
}
foreach {key maximum} {
    PCW_ACT_APU_PERIPHERAL_FREQMHZ 666.667
    PCW_UIPARAM_ACT_DDR_FREQ_MHZ 533.334
} {
    set actual [get_property CONFIG.$key $ps]
    if {![string is double -strict $actual] || $actual > $maximum} {error "Frequency exceeds previous target: $key=$actual"}
}
make_wrapper -files [get_files */probe.bd] -top
add_files [glob project/ps7_probe.gen/sources_1/bd/probe/hdl/probe_wrapper.v]
set_property top probe_wrapper [current_fileset]
write_hw_platform -fixed -file probe.xsa
puts "TEZUKA_PS7_PROBE_COMPLETE"
close_project
exit
