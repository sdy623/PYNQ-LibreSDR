# LibreSDR Rev.5 board handoff

Use a matching static ADI hardware handoff for `boards/libresdr`. The software
build does not substitute another board's PS7, DDR, pins, XSA or boot binaries.
For a hardware rebuild, see [HARDWARE.md](../../HARDWARE.md) and
[简体中文](../../HARDWARE.zh-CN.md).

## Required inputs

The selected hardware asset is placed in `inputs/hardware/` by default, or in
an explicit `HARDWARE_DIR`. Its relative-path `manifest.json` records:

- `target=libresdr`, an identity, source lineage and a review record;
- XSA, HWH and bitstream from one export, verified byte-for-byte against XSA;
- an ARM32 little-endian FSBL generated using that XSA's PS7 initialization;
- the paired Linux DTB and complete `linux/libresdr.dts` / `uboot/libresdr.dts`;
- payload size/integrity records and the actual approval scope.

The retained r5 asset is approved for `EXPERIMENTAL_IMAGE_ASSEMBLY_ONLY`.
That status does not mark a new image or new hardware implementation as
board-tested. New handoffs require their own review.

## Static contract

UART0/MIO14–15, CLG400, PS 50 MHz, MIO banks 3.3/2.5 V, Ethernet MIO46,
USB MIO47 and disabled SD card detect are the selected r5 settings. Effective
CPU/DDR are 650/525 MHz with 1 GiB RAM, HP1/HP2 at 100 MHz and 16 PL interrupts.
DDR device, training and board-delay settings remain unchanged.

| Path | Register window | IRQ_F2P | GIC / DT SPI | Control clock |
|---|---|---:|---:|---|
| RX DMAC → HP1 | `0x7c400000/0x1000` | 13 | 89 / 57 | FCLK0, `clkc 15` |
| TX DMAC → HP2 | `0x7c420000/0x1000` | 12 | 88 / 56 | FCLK0, `clkc 15` |

RF GPIOs are Linux 98–102, corresponding to EMIO44–48. RF reference is
40 MHz, separate from the 50 MHz PS reference. The TX DMA destination is AXIS.
[DTS.md](DTS.md) explains the two boot stages and explicit RF driver profile.

FSBL loads the static PL once; U-Boot loads the FIT kernel/DT and does not
reload PL. Linux IIO owns the ADI DMA. PYNQ/Jupyter is optional: do not hand
these DMA engines to `pynq.lib.dma.DMA` or overwrite the FPGA while IIO is
bound. Read matching HWH metadata with `download=False`.

## Acceptance

[The r5 review](R5_REVIEW.md) records the retained implementation result and
open Ethernet/physical-speed-grade/LVDS/CDC questions. Earlier r5 software was
used on the board; the new Yuri image has not yet passed its own cold-boot and
reception acceptance. Restore a verified full-card backup or matching boot
files if a later deployment fails; do not assume a spare original card exists.
