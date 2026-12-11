# Retained r5 hardware: experimental image assembly

The r5 handoff was approved for **EXPERIMENTAL_IMAGE_ASSEMBLY_ONLY**.
PYNQ-LibreSDR reuses that same hardware asset. The approval applies to the
retained payloads and scope, not to a new Vivado build or Yuri cold boot.

## Verified source and implementation

The source is the original `sdy623/hdl` LibreSDR project at
`5b9bcef97dec9202b1c5d43871a1ca2c543c0460`, with the reviewed UART/PS/USB/SD/TCXO
and VIO changes now committed directly in `vendor/hdl`. The exact release
source pin is in `sources.lock.json`.

**VERIFIED — retained r5 build records:**

- Vivado/Vitis 2022.2 produced paired XSA, HWH, bitstream, PS7 initialization
  and FSBL. FSBL uses UART0 and DEBUG_INFO; its standard banner appears after
  `ps7_init()` and cannot locate a failure inside DDR initialization.
- CPU 650 MHz, DDR 525 MHz / 1 GiB; DDR device/training/board-delay fields
  preserved. HP1/HP2 remain 100 MHz with 16 PL-to-PS interrupts.
- UART0/MIO14–15, CLG400, PS 50 MHz, MIO banks 3.3/2.5 V, Ethernet MIO46,
  USB MIO47 and disabled SD card detect are present in the final HWH.
- WNS/WHS/WPWS: **+0.324/+0.037/+0.264 ns**; zero unclocked and unconstrained
  internal endpoints. TCXO-derived clock periods are 25/10/5 ns. Four PPS
  synchronizer registers have ASYNC_REG; only arrival at the first D is excepted.
- Linux DT/HWH agreement: RX IRQ_F2P13→GIC89/SPI57; TX12→88/56; FCLK0/clkc15
  controls both DMAs; TX destination is AXIS; RF GPIO98–102.
- The original VIO revision refresh retained **775 CONFIG values**. Original
  serial DAC RTL passed a simulation of 24 exact 16-bit transfers.

The historical RF binding was AD9363A. Yuri selects AD9361 in the final Linux
DT only; it retains 1R1T, initial 30.72 MSPS / 18 MHz bandwidth, TX attenuation
89.75 dB and the managed TX LO policy. The DDS-zero startup policy is a separate
Linux service prerequisite. None of these changes adds an ISDB FPGA receiver.

## Open acceptance items

| Item | Evidence and consequence |
|---|---|
| Ethernet reset | The selected Tezuka setting is MIO46; the Rev.5 schematic says MIO9. Retain the conflict and check reset/link behavior on the actual board. |
| Speed grade | Project `xc7z020clg400-2`; schematic `-1`; actual chip marking unconfirmed. Timing for `-2` does not establish timing for `-1`. |
| External LVDS | RX/TX min/max delays and board skew remain open. Enabled digital tuning is not full interface STA. |
| CDC | 136 Critical endpoints/clock pairs matched r4: 134 ADI DMA request/EOT/ID structures and two BUFGMUX selects. The 12 TCXO-related entries were Info. Protocol/board acceptance remains open. |
| New software release | Earlier r5 software booted and was used for network/IIO work. Yuri still requires its own cold boot, USB/ZOCL/RF calibration and sustained-capture checks. |

Before any later deployment, retain a verified full-card backup and matching
boot files. Recovery uses those backups; a second original Tezuka card is not
assumed. Source preparation and image assembly do not perform card writes,
QSPI flashing or board operations.
