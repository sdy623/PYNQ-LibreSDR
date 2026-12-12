# Yuri 0.1.0-rc.2 — TX startup and Jupyter name patch

This rootfs-only release candidate uses the exact rc.1 partition table and boot
partition, including the existing AD9361 FIT, kernel, FPGA, and boot scripts.
It introduces no new packages, hardware changes, board-specific serial number,
or settings carried from the running card.

## Connect

- Jupyter: `http://jupyter.libresdr-yuri.local`. The existing board HTTP service
  on port 80 redirects to Jupyter on 9090. You do not need to type the port;
  the browser can show it after the redirect.
- SDR++: refresh the **PlutoSDR** source, or use `ip:libresdr-yuri.local`.
  The existing `_iio._tcp` announcement and device name are unchanged.
- Direct USB Ethernet connection without DHCP: set the PC's direct-only adapter
  to `192.168.1.11/24` without a gateway, and the board's existing fallback is
  `192.168.1.10/24`. This is the tested PC layout. Stock Avahi still prefers
  the compatibility address when both board IPv4 addresses are present; a PC
  with only `169.254/16` is not promised automatic discovery in that case.
- The dedicated Jupyter mDNS record is reconciled with eth0. It tracks
  DHCP/manual IP addresses when present, the
  compatibility address in direct mode, and IPv4LL when that is the only IPv4.
  It is withdrawn when the link is down. The helper uses an Avahi forward-only
  record so the original hostname keeps the reverse record. No public DNS
  service is added.

## Patch and verification

The new pre-start drop-in runs before the unchanged RX-only guard. It verifies
the board/idle devices, powers down the TX LO, and lets the existing guard
read back the LO, clear and verify all four DDS scales, and prevent `iiod`
from starting on any failure. It does not guarantee RF silence during the
driver's earlier power-on calibration. No invented serial replaces `[unknown]`.

Use **Ubuntu 22.04 WSL** and a fresh output directory:

```sh
make test
make image BASE=/path/to/accepted-rc1.img.gz OUT="$PWD/dist-next"
```

`BASE` selects the original rc.1 artifact if available. A clean build can also
use the normal [build recipe](../../BUILD.md), which uses the same runtime files.
The patch recipe uses a temporary
ext4 partition on WSL-native storage (reserve at least 9 GiB there) and leaves
only the complete `.img.gz` and small acceptance records in `OUT`. It does not
modify the shared maintained rootfs, the original rc.1 gzip or any card. Recovery
is to keep/reselect rc.1, not to patch a running board. The new candidate must
have its own cold boot and live mDNS/SDR++ checks before field acceptance.

**VERIFIED (offline):** the six Ubuntu 22.04 unit checks passed. On an isolated
Ethernet pair the exact ARM alias process and native Avahi at the shipped
Jammy version answered queries for the new Jupyter hostname, the original Yuri
hostname and the original IIO service at the same time. See
`mdns-acceptance.json` in the [rc.2 prerelease](https://github.com/sdy623/PYNQ-LibreSDR/releases/tag/v0.1.0-rc.2). This fixture did not access
the board or test RF. The existing Jupyter port-80 redirect was already verified
against rc.1 at the selected hostname; those files are not changed by rc.2.

## 中文速查

- **Jupyter**：输入 `http://jupyter.libresdr-yuri.local`，原有 HTTP 入口会自动跳转到 9090。
- **SDR++**：刷新 PlutoSDR 源，原地址 `ip:libresdr-yuri.local` 不变；未知序列号留空。
- **直连**：电脑网卡 `192.168.1.11/24`（无网关），板卡继续用原有 `192.168.1.10/24` 回退。电脑只有 `169.254/16` 而板卡同时通告 `192.168.1.10` 时，仍需同网段配置。
- **启动修复**：主动关闭 TX LO，原保护读回、清零并验证四路 DDS，才开放 IIO。原内核、FPGA、FAT 启动分区不改。
- **交付**：只保留新的压缩整卡和验收记录；rc.1 与当前卡均保留。新镜像未上板，冷启动和实际发现需单独验收。
