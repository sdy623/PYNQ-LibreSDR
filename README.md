# PYNQ-LibreSDR — Yuri

[简体中文](README.zh-CN.md)

A standalone SD-card system for **LibreSDR Rev.5**: static ADI FPGA design,
Linux IIO, network SDR access, and an optional PYNQ/Jupyter environment.

**0.1.0-rc.2 · Yuri** is a prerelease. Image validation and board acceptance
are recorded separately in [the release notes](RELEASE_NOTES.md). The software stack uses PYNQ
3.0.1, Ubuntu 22.04 armhf, and ADI Linux 5.15.36.

## Connect and receive

1. Back up your current card. Write the complete `.img.gz` release image to an
   SD card of at least 16 GB, and complete the writer's verification step.
   A compressed image still requires verification; the boot-files ZIP alone
   is not a complete system.
2. Connect RX1 to a suitable receive signal, connect Ethernet, and boot the
   board. Use a trusted local network.
3. Select the PlutoSDR source in SDR++, refresh devices, and select LibreSDR.
   The board advertises the IIO service through Avahi. You can also connect
   an IIO client explicitly with `ip:<board-address>`.
4. Open `http://jupyter.libresdr-yuri.local` for Jupyter (or `http://<board-address>:9090`). The `LibreSDR.ipynb` notebook
   inspects the installed system without loading a different FPGA design.

Ethernet first requests DHCP. Without a lease, the release provides a
compatibility address **192.168.1.10/24** plus IPv4 link-local. For a direct
cable, use **192.168.1.11/24** without a gateway on the PC's dedicated
adapter. When Avahi advertises the compatibility address, a PC with only
169.254/16 cannot reach it.

The initial Linux account and Notebook password are `xilinx` / `xilinx`.
Change both before using an untrusted network. IIO streaming and mDNS have no
login protection; do not expose them directly to the Internet.

## What Yuri includes

- **AD9361 driver profile:** software RX tuning range 70 MHz–6 GHz; the
  physical RF component and extended-band reception still require verification.
  The approved 1R1T, reference clocks, and initial sampling parameters remain.
- **Receive-safe startup:** the TX LO is powered down and four DDS scales
  are zeroed before iiod starts. A failed safety check prevents iiod startup.
- **Network discovery:** Avahi advertises `_iio._tcp` on port 30431, with a
  device description compatible with SDR++ and libiio 0.24.
- **Root filesystem check:** the root partition initially mounts read-only;
  the normal system check precedes its read-write remount.
- **Time floor:** 2026-12-11 00:00:00 UTC is the minimum initial system time.
  A later saved time or network time takes precedence.
- **Release identity:** `cat /etc/os-release` identifies Yuri. `uname -a`
  reports the real kernel; its module ABI has not been renamed for branding.

Jupyter is optional. Disabling `jupyter.service` leaves Linux IIO and iiod
running. Do not download an arbitrary PYNQ overlay while IIO owns the FPGA.

## Build the system

Use **one Ubuntu 22.04 x86-64 environment** for hardware and software.
The separate FPGA/PS7 build requires Vivado/Vitis 2022.2; PetaLinux is not
required. Ubuntu 24.04 remains supported by the software recipes for existing
users, but a second distro is not required. Host tools are selected for their
own Ubuntu release, not copied from another distro's compiled cache.
Pinned source dependencies are Git submodules, not floating branch downloads.

```bash
git clone --recurse-submodules https://github.com/sdy623/PYNQ-LibreSDR.git
cd PYNQ-LibreSDR
make help
make bootstrap
make preflight
```

Follow [the build recipe](bootkit/BUILD.md) to provide the matching hardware
asset or build it from the pinned HDL, then generate a new image. Keep source
trees and large build caches on a Linux filesystem. The default maintained
rootfs is `~/pynq-libresdr/userspace/rootfs/`; named runs link to that active
tree rather than duplicating it. Partition images and raw SD images are
temporary: after complete validation, only `.img.gz` and small delivery and
diagnostic files remain. WSL packaging requires an explicit backing-storage
budget; see [storage and recovery](bootkit/BUILD.md#one-maintained-rootfs-not-a-copy-per-version).
The build never writes a card or operates the board.

The HDL keeps the history of [sdy623/hdl](https://github.com/sdy623/hdl), with
the reviewed Rev.5 fixes applied in that repository rather than hidden in a
second copy. See [hardware provenance and limits](bootkit/HARDWARE.md).

## Project map

- [Build and recovery](bootkit/BUILD.md)
- [Runtime services and root filesystem](bootkit/ROOTFS.md)
- [Hardware and board assumptions](bootkit/HARDWARE.md)
- [Sources and licenses](bootkit/REFERENCES.md)
- [Release metadata](release.json)

This repository's integration code is BSD-3-Clause. Upstream projects and
packages retain their own licenses; see [NOTICE](NOTICE).
