# The pinned source carries VIO 3.0 r22 (2021.2); Vivado 2022.2 supplies r23.
# This VIO has five input probes and no output probes. Preserve all settings.
set bootkit_vio [get_ips vio_0]
if {[llength $bootkit_vio] != 1} {error "Expected exactly one vio_0"}
set bootkit_vio_before [dict create]
foreach key [lsort [list_property $bootkit_vio]] {
    if {[string match {CONFIG.*} $key]} {
        dict set bootkit_vio_before $key [get_property $key $bootkit_vio]
    }
}
report_ip_status -file bootkit-ip-before.txt
if {[get_property IS_LOCKED $bootkit_vio]} {upgrade_ip $bootkit_vio}
set bootkit_vio_after [dict create]
foreach key [lsort [list_property $bootkit_vio]] {
    if {[string match {CONFIG.*} $key]} {
        dict set bootkit_vio_after $key [get_property $key $bootkit_vio]
    }
}
if {$bootkit_vio_before ne $bootkit_vio_after} {error "VIO CONFIG changed during revision refresh"}
if {[get_property IS_LOCKED $bootkit_vio]} {error "VIO remains locked"}
set bootkit_vio_record [open bootkit-vio-config.tsv w]
dict for {key value} $bootkit_vio_after {puts $bootkit_vio_record "$key\t$value"}
close $bootkit_vio_record
report_ip_status -file bootkit-ip-after.txt
generate_target all $bootkit_vio
puts "BOOTKIT_VIO_CONFIG_PRESERVED [dict size $bootkit_vio_after]"
