# Build the LibreSDR Rev.5 static hardware

[简体中文](HARDWARE.zh-CN.md)

The software image consumes a reviewed XSA/bitstream/FSBL handoff and does not
run Vivado. Rebuild hardware only when changing the FPGA or PS configuration.
Use Vivado and Vitis **2022.2** on a Linux build host; PetaLinux is not required.
Keep the licensed tool installation outside this repository.

## Use the corrected source, not a patch overlay

`vendor/hdl` retains the original `sdy623/hdl` history. The `libresdr-yuri-r5`
commit carries the same six source-file changes used for the reviewed r5 build,
plus English and Chinese change notes. Its parent is
`5b9bcef97dec9202b1c5d43871a1ca2c543c0460`.
The exact release revision is recorded in `sources.lock.json`.

`hardware.py prepare` checks that this submodule is clean and at the locked
revision, then exports it into a **new** build directory. It does not reapply
UART, PS, VIO or TCXO patches. The older archive-based Python preparation
interface remains available for locks without `source_mode=submodule`.

From the repository root:

```bash
make sources
make hardware RUN=rev5-hw01 TOOLCHAIN=/opt/Xilinx JOBS=4
```

Use the actual installation path containing `Vivado/2022.2`, `Vitis/2022.2`
and `Vitis_HLS/2022.2`. The recipe prepares local host dependencies, checks
vendor tool output, builds ADI IP, runs implementation, exports XSA/HWH/bit and
builds FSBL from the **same XSA**. Each run uses a separate HOME and temporary
directory. It refuses to overwrite an existing hardware project. See
[BUILD.md](BUILD.md) for the producer/consumer handoff commands.

The underlying source-only step, which does not invoke Vivado, is:

```bash
cd bootkit
python3 -B hardware.py prepare --work-dir "$HOME/build/libresdr-hw01" --rev5-io-timing
```

The generated `preparation.json` records the actual Git revision and
`patches_applied=false`. Keep its `changes.patch`, build logs, timing/CDC/I/O
reports and same-XSA FSBL evidence with a hardware release.

## What r5 fixes

- UART0 is explicitly on MIO14–15; PS package is CLG400.
- PS reference is 50 MHz; MIO banks are 3.3/2.5 V; CPU target is 650 MHz.
- Ethernet reset retains the selected MIO46; USB reset is MIO47; SD card detect
  is disabled because MIO50 is not connected for that purpose.
- The 40 MHz TCXO and its related clocks are timed. The external reference
  synchronizer is marked `ASYNC_REG`; only the asynchronous input to its first
  D pin is excepted.
- The input-only VIO is refreshed for Vivado 2022.2 only if all CONFIG values
  remain identical.

DDR part, training and board delays, AXI connections, RF datapath and LVDS
pin assignments remain unchanged. The exported r5 configuration is CPU
650 MHz, DDR 525 MHz / 1 GiB, HP1/HP2 100 MHz and 16 PL-to-PS interrupts.

**VERIFIED — retained r5 build:** Vivado/Vitis 2022.2 produced matching
XSA/HWH/bit/PS7 initialization/FSBL. Internal WNS/WHS/WPWS was
+0.324/+0.037/+0.264 ns, with zero unclocked or unconstrained internal endpoints.
VIO refresh preserved 775 CONFIG values. These are historical build results,
not a new implementation run of the release Git commit.

## Package the handoff separately from source

Hardware binaries belong in a versioned Release asset, not the Git source
history. A consumable asset contains `system_top.xsa`, `system.hwh`,
`system_top.bit`, `fsbl.elf`, `libresdr.dtb`, `linux/libresdr.dts`,
`uboot/libresdr.dts`, `manifest.json` and the named review record. Include
PS7 initialization and the matching timing/CDC/FSBL provenance for rebuilding
and review. Retain original module notices and the corresponding HDL source
revision; see [the HDL distribution notes](../vendor/hdl/projects/libresdr/YURI_R5.md#distribution).

`approval.status=APPROVED` with scope `EXPERIMENTAL_IMAGE_ASSEMBLY_ONLY`
authorizes assembly using that reviewed handoff. New hardware builds produce
pending handoffs: the previous approval is not inherited automatically.

## Board checks that remain open

- Ethernet MIO46 is the selected Tezuka setting; the Rev.5 schematic says MIO9.
- The project is `xc7z020clg400-2`; the schematic lists `-1`, and the physical
  speed-grade marking is unconfirmed. The `-2` timing result does not cover `-1`.
- External RX/TX LVDS min/max delays, board skew and ADI handshake CDC still
  require acceptance. Digital interface calibration does not replace STA.
- Earlier r5 software was used on the user's board. The **new Yuri image**
  still needs its own cold boot, USB/ZOCL/IIO and sustained-capture validation.

Back up the complete current SD card before a hardware deployment. Recovery
uses a verified full-card backup or preserved matching boot files; do not assume
a second original card is available. No build target writes a card, flashes
QSPI or operates the board.
