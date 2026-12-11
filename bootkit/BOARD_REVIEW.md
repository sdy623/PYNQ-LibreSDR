# LibreSDR Rev.5 compatibility review

The Yuri release reuses the reviewed **r5 static ADI design**. Its source
lineage is the original `sdy623/hdl` libresdr branch plus the corrections
preserved in the pinned HDL submodule. See [HARDWARE.md](HARDWARE.md) for
build and reconstruction instructions.

## Effective configuration

| Item | r5 configuration |
|---|---|
| Zynq build target | xc7z020clg400-2 |
| PS reference clock | 50 MHz |
| CPU / DDR | 650 / 525 MHz; 1 GiB DDR address space |
| MIO bank 500 / 501 | 3.3 / 2.5 V |
| Console | UART0, MIO14–15, 115200 baud |
| Ethernet reset | MIO46, following the selected Tezuka configuration |
| USB reset | MIO47 |
| SD card detect | Disabled; the indicated detect pin is not connected |
| RF reference / TCXO | 40 MHz; 25 ns primary clock constraint |
| RX / TX DMA path | HP1 / HP2; matched IRQ, clock and GPIO device-tree mapping |

The original DDR device, training and board-delay settings are retained.
The 50 MHz reference requires an explicit 650 MHz CPU target to avoid Vivado
rounding the previous request up to 675 MHz.

**VERIFIED — retained r5 build evidence:** internal timing WNS +0.324 ns,
WHS +0.037 ns, no clockless registers, and no unconstrained internal
endpoints. XSA/HWH/bitstream and FSBL come from the same hardware export.
Yuri does not rebuild this hardware merely to change the Linux RF profile.

## Limits that remain relevant before board acceptance

- **Ethernet reset:** the Rev.5 schematic identifies MIO9, whereas this
  retained configuration uses MIO46. The difference is preserved explicitly;
  it is not dismissed as unused metadata.
- **Speed grade:** the build targets -2, while the schematic lists -1.
  The actual device marking has not been established for this release's
  acceptance record; -2 timing is not a -1 timing result.
- **External LVDS:** min/max board delays and skew are not fully closed by
  the internal timing report. Digital tuning does not replace those checks.
- **CDC:** the retained ADI handshake and clock-select paths require
  protocol/interface acceptance; zero new clockless paths is not complete
  CDC sign-off.
- **New image:** cold boot, DHCP and direct-cable discovery, ZOCL, USB,
  calibration, sustained IQ transport, and RF reception need an acceptance
  record for the named Yuri image.

The AD9361 profile is a Linux driver configuration. It preserves the same
FPGA, 1R1T and clock settings; it does not establish the physical RF chip's
part number or extended-band performance.

## Recovery

Preserve a verified backup of the card before writing an image. If the new
system cannot boot, restore that backup using a card reader and validate the
write. Do not assume a second untouched card is available. This repository's
build targets neither write cards nor flash QSPI.
