# Runtime services and root filesystem

[简体中文](ROOTFS.zh-CN.md)

For first connection and default credentials, see the [English quick start](../README.md#connect-and-receive)
or [中文入门](../README.zh-CN.md#接线后开始接收).

## Jupyter is optional; the IIO base remains available

Open `http://<board-address>:9090` for the bundled Notebook environment.
`LibreSDR.ipynb` inspects versions and devices without programming the FPGA.
To stop the web environment while continuing to use SDR++:

```bash
sudo systemctl disable --now jupyter.service
# Enable it again when needed:
sudo systemctl enable --now jupyter.service
```

iiod does not depend on Jupyter. The static FPGA design is loaded by the boot
chain; do not call `Overlay.download()` while the Linux IIO drivers own it.
ADI DMAC belongs to IIO, not `pynq.lib.dma.DMA`.

## Network access without a temporary console command

Yuri requests DHCP on Ethernet. When no lease is available, the compatibility
address is `192.168.1.10/24`. IPv4 link-local addressing also supports a
computer configured for automatic addressing on a direct cable. No DHCP
server is enabled on the board.

Avahi publishes `_iio._tcp` on TCP 30431. The libiio model name identifies
LibreSDR Rev.5 and Yuri, rather than claiming that a software profile proves
the physical chip model. A missing serial is represented as empty for older
libiio/SDR++ description parsing; an existing serial is not invented or replaced.

The default hostname is `libresdr-yuri`; clients with mDNS support can use
`libresdr-yuri.local`. See [the runtime policy](target/RUNTIME.md) for the
lease, link-change, address-conflict, and time-restoration behavior.

The fixed address follows the public LibreSDR firmware port's documentation.
Tezuka's `192.168.2.1` belongs to `usb0`; its Ethernet configuration defaults
to DHCP. These are different interfaces, not interchangeable defaults.

Use a trusted LAN. IIO and mDNS are not authenticated services. Change the
initial Linux and Notebook passwords before exposing the device to others.

## Time and distribution identity

`release.json` is the source for the Yuri version and initial-time floor.
The minimum is **2026-12-11 00:00:00 UTC**; an already later clock or saved
network time must not be reset backwards on every boot. Network time remains
the preferred source when available.

```bash
cat /etc/os-release
uname -a
```

The first command reports the distribution and Yuri codename. The second
reports the actual kernel and node name. The kernel release remains
`5.15.36-libresdr-pynq`, matching its installed modules and ZOCL; renaming that
ABI string is not required to brand the distribution.

## Receive-safe startup

The approved device tree keeps the TX LO powered down and TX attenuation at
89.75 dB. Before iiod starts, the RX-only initializer checks that baseline,
zeros the four DDS scale attributes, and verifies them. Failure prevents
network IIO startup rather than bypassing the check. It does not tune RX,
start a buffer, or restore a nonzero DDS value.

Read-only verification on the board:

```bash
systemctl status iiod --no-pager
sudo python3 /usr/local/share/libresdr/rx_only.py verify
```

The AD9361 software profile changes the driver's permitted tuning range.
The release keeps 1R1T and the existing initial clocks and bandwidth; extended
RF performance is a separate board measurement.

## Image ownership, first boot, and recovery

The root filesystem is based on the fixed official PYNQ Jammy ARM archive.
The composer installs the matching kernel modules, ZOCL, libiio/iiod,
libad9361, pylibiio, pyadi-iio, and the release policy. It preserves the
Ubuntu/PYNQ environment and per-package notices.

The host maintains one editable rootfs directory at
`~/pynq-libresdr/userspace/rootfs/`. Run views contain configuration and links,
not another copy of that directory; they reference active content rather than
historical snapshots. See [build storage and recovery](BUILD.md#one-maintained-rootfs-not-a-copy-per-version).
The ext4 partition exists only during default image packaging, and is removed
after the complete image passes validation. A failed attempt retains its
remaining scratch files and logs.

Before producing a distributable image, the composer clears the common
machine ID and removes the official archive's generic SSH host-key files from
the maintained build tree.
SSH generates host keys on the device. No private keys are supplied by this
repository.

The image masks the generic `bootpy.service`, `clear_pl_statefile.service`,
and `resizefs.service`: no arbitrary boot-partition Python execution, implicit
PL reset, or automatic partition rewrite. Jupyter and the independent iiod
service remain enabled.

The kernel starts with `root=/dev/mmcblk0p2 ro`. The root fstab entry uses
check pass 1; the existing filesystem check runs before the ordinary
read-write remount. The FAT boot partition is normally mounted read-only.
Do not repair a mounted root filesystem or treat a failed write as a reason
to skip card verification.

## What host validation establishes

The build checks the actual ext4 contents, ownership/modes, hard and symbolic
links, kernel/module pairing, service files, package inventory, and release
policy. ARM user-mode QEMU can test imports and installed tools; it does not
execute the Zynq boot chain or validate the physical RF interface.

Whole-card acceptance additionally checks the partition layout and boot
payloads, then compares the complete decompressed `.img.gz` with its input.
Cold boot, DHCP/direct-cable discovery, Jupyter login, DDS state, and real
reception must be recorded for the named image on a board.
