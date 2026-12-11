# Linux and U-Boot device trees

`linux/libresdr.dts` describes the static ADI IIO/DMA design, Ethernet, SD,
USB and optional ZOCL. `uboot/libresdr.dts` enables the boot-stage SD, UART and
Ethernet paths. Both use 1 GiB RAM, UART0 at 115200 and a 50 MHz PS reference.
QSPI is disabled and U-Boot does not reload PL.

## Validate the effective tree

The software recipe compiles both trees against their pinned source versions.
Image assembly checks the actual U-Boot ELF's embedded DT, Linux DT/HWH
mapping and matching kernel/modules. From `bootkit/`, a separate mapping check is:

```bash
python3 -B boards/libresdr/verify_dts.py \
  --dtb path/to/final/system.dtb \
  --hwh inputs/hardware/system.hwh \
  --rf-profile ad9361 \
  --output work/dt-mapping.json
```

Use the HWH from the selected handoff. The final Yuri image selects
`RF_PROFILE=ad9361`: final DT staging changes only the RF `compatible` to
`adi,ad9361` while preserving the r6 `root=/dev/mmcblk0p2 ro` policy.
The historical hardware handoff/source tree remains `adi,ad9363a`.
For that pre-staging tree, omit the RF option or explicitly use `ad9363a`.
The validator never accepts an unspecified 936x binding.

The pinned driver publishes RX 70 MHz–6 GHz and a 56 MHz RF-bandwidth ceiling
in AD9361 mode; its initial bandwidth remains 18 MHz, sample rate 30.72 MSPS,
and channel declaration 1R1T. External reference, internal RX/TX LO and ENSM
settings remain unchanged. MCS/external-LO requests are no longer rejected
solely by the AD9363A device ID, but neither feature is automatically enabled.
Physical chip identity and extended-band performance require separate evidence.

## Mapping that must not be copied from another board

| Path | Window | IRQ_F2P | GIC / DT SPI | DMA endpoint |
|---|---|---:|---:|---|
| RX | `0x7c400000/0x1000` | 13 | 89 / 57 | 64-bit FIFO → AXI memory |
| TX | `0x7c420000/0x1000` | 12 | 88 / 56 | AXI memory → 64-bit AXIS |

Both DMA control clocks are FCLK0 / `clkc 15`. IRQ_F2P numbers are not DT SPI
numbers. RF `en_agc/sync/reset/enable/txnrx` use EMIO44–48, Linux GPIO98–102;
Tezuka's GPIO66/67 belong to a different design. The 40 MHz RF and 50 MHz PS
references remain distinct.

The Linux fragment enables the RTL8211E PHY driver. Ethernet reset retains
MIO46 in FSBL, with the schematic MIO9 conflict recorded in the hardware
review. SD uses `broken-cd` and `disable-wp`, not the unconnected MIO50.
The pinned ADI `ci_hdrc` path initializes ULPI and pulses MIO47; an added
external nop-PHY would select a different path and is not used.

ZOCL is a static node without fabricated register/IRQ resources; CMA is
128 MiB. Linux IIO retains DMA ownership. U-Boot disables persistent environment,
SPL, automatic preboot and FPGA commands. Its embedded DT is checked in the
same ELF loaded by FSBL.

**PENDING:** Yuri cold boot, USB/ZOCL behavior, RF calibration and sustained
capture. Compiled DT and driver declarations are the static contract, not a
measurement of those board behaviors.
