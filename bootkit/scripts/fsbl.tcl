# Build only from the XSA supplied by this same hardware build.
if {$argc != 1} {error "Pass the exported board XSA"}
set hw [hsi::open_hw_design [lindex $argv 0]]
hsi::generate_app -hw $hw -app zynq_fsbl -proc ps7_cortexa9_0 -os standalone -dir fsbl
# Keep generated PS7 tables untouched. The standard debug macro enables the
# banner, boot-mode, partition and failure messages after PS7 initialization.
set compiler_dir $::env(XILINX_VITIS)/gnu/aarch32/lin/gcc-arm-none-eabi/bin
if {![file executable $compiler_dir/arm-none-eabi-gcc]} {error "ARM FSBL compiler missing"}
set ::env(PATH) "$compiler_dir:$::env(PATH)"
puts "BOOTKIT_FSBL_CFLAGS=-DFSBL_DEBUG_INFO"
puts [exec make -C fsbl CFLAGS=-DFSBL_DEBUG_INFO 2>@1]
hsi::close_hw_design $hw
puts "BOOTKIT_FSBL_COMPILED"
exit
