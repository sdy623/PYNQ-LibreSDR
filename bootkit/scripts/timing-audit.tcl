# Read an actual routed checkpoint and retain coverage, not only WNS.
if {$argc != 2} {error "Pass routed checkpoint and new report directory"}
open_checkpoint [lindex $argv 0]
set out [lindex $argv 1]
report_clocks -file $out/clocks.rpt
report_clock_interaction -file $out/clock-interaction.rpt
report_cdc -details -file $out/cdc.rpt
report_exceptions -file $out/exceptions.rpt
report_timing_summary -check_timing_verbose -report_unconstrained -max_paths 20 \
    -file $out/timing-summary.rpt
report_timing -delay_type min_max -max_paths 40 -nworst 1 \
    -path_type full_clock_expanded -file $out/critical-paths.rpt
set f [open $out/tcxo-objects.tsv w]
puts $f "object\tclock\tperiod_ns\tmaster"
foreach p {mmcm_adv_inst/CLKOUT0 mmcm_adv_inst/CLKOUT1 mmcm_adv_inst/CLKOUT2} {
    set clocks [get_clocks -of_objects [get_pins $p]]
    foreach clock $clocks {
        puts $f "$p\t$clock\t[get_property PERIOD $clock]\t[get_property MASTER_CLOCK $clock]"
    }
}
close $f
set f [open $out/pps-sync.tsv w]
puts $f "cell\tASYNC_REG"
for {set i 0} {$i < 4} {incr i} {
    set name [format {ref_pll/refsmp_reg[%d]} $i]
    set cell [get_cells $name]
    if {[llength $cell] != 1} {error "PPS synchronizer cell missing: $name"}
    puts $f "$name\t[get_property ASYNC_REG $cell]"
}
close $f
report_timing -from [get_cells {ref_pll/refsmp_reg[0]}] \
    -to [get_cells {ref_pll/refsmp_reg[1]}] -delay_type min_max \
    -file $out/pps-internal-timing.rpt
puts "BOOTKIT_TIMING_AUDIT_COMPLETE"
close_design
exit
