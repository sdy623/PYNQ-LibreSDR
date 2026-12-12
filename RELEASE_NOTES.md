# Yuri 0.1.0-rc.2 — TX and Jupyter mDNS fix

Root-filesystem-only prerelease for **LibreSDR Rev.5**. The rc.1 boot partition,
FPGA, AD9361 FIT and Linux kernel are reused byte-for-byte.

- Receive startup actively shuts down the TX LO; the original guard verifies
  it, zeros and reads back all four DDS scales, and blocks iiod on failure.
- Jupyter gets **`http://jupyter.libresdr-yuri.local`**. The existing HTTP
  listener redirects to port 9090. The original `libresdr-yuri.local` name and
  `_iio._tcp` announcement remain available for SDR++.
- For direct Ethernet without DHCP, use `192.168.1.11/24` on the dedicated PC
  interface (no gateway), against the board's `192.168.1.10/24` fallback.
  IPv4LL alone cannot reach the advertised compatibility address.
- Unknown board serial numbers stay blank. No new binary packages are included.

Download `libresdr-pynq-yuri-0.1.0-rc.2.img.gz` (2,081,202,965 bytes compressed;
8,859,418,624 bytes expanded). Back up your card, use an SD card of at least
16 GB, and finish the writer's verification. Do not expose the system or its
unauthenticated IIO service to untrusted networks.

**Verified offline:** ext4 read-only check, full gzip readback, rootfs-path
readback, and isolated Ethernet mDNS for both hostnames and the original IIO
service. **Pending on this candidate:** card write, board cold boot, Windows
SDR++ and Jupyter on the real direct link, RF and sustained IQ.

The rootfs patch recipe and the full image recipe share the same runtime files.
See [reproduction](https://github.com/sdy623/PYNQ-LibreSDR/blob/v0.1.0-rc.2/bootkit/releases/yuri-rc2/README.md).
Corresponding sources and notices for the unchanged binary packages are attached
alongside the image. See `source-coverage.json` and the separate source manifests.

## 中文

**Yuri 0.1.0-rc.2** 只修根分区，原启动分区、FPGA、内核和 AD9361 FIT 不变。
每次开机先关闭 TX 本振，原保护读回确认并清零四路 DDS，再开放 IIO。
Jupyter 可输入 `http://jupyter.libresdr-yuri.local`，不用手填端口；原 SDR++ 主机名和 IIO 通告保留。
直连电脑专用网卡使用 `192.168.1.11/24`（无网关），对接板卡的 `192.168.1.10/24`。
全镜像解压比对、ext4 只读检查及隔离 mDNS 联测通过；本候选尚未写卡或上板冷启动。

---

# Yuri 0.1.0-rc.1

First PYNQ-LibreSDR release candidate for **LibreSDR Rev.5**.
The complete SD image is built and host-validated. This candidate has not yet
been cold-booted on the board. Binary assets are staged in the draft release
with their corresponding-source archives, package inventories and notices.

## Included

- Static ADI FPGA design, Linux 5.15.36, PYNQ 3.0.1 / Ubuntu 22.04 armhf,
  libiio 0.24, libad9361 and pyadi-iio.
- AD9361 software driver profile; the retained hardware remains 1R1T.
- DHCP first, IPv4 link-local for direct cables, and a conflict-checked
  **192.168.1.10/24** compatibility address when no DHCP lease is available.
- Avahi IIO discovery and the device label **LibreSDR Rev.5 (Yuri)**.
- Four DDS scales zeroed before iiod starts; TX LO remains powered down.
- Root initially mounted read-only for the normal filesystem check.
- Initial time floor **2026-12-11 00:00:00 UTC**; later saved/NTP time wins.
- Yuri OS release identity, optional Jupyter, English-first and Chinese docs.

The HDL fixes are on `sdy623/hdl` branch `libresdr-yuri-r5`, commit
`c3ed3038d5b35158a2f0009c1538cdb7fe8a7014`, preserving the original HDL history.
Other source dependencies are pinned submodules. PetaLinux is not required;
Vivado/Vitis 2022.2 is needed only to rebuild the hardware package.

## Assets and checks

| Asset | Use |
|---|---|
| `libresdr-pynq.img.gz` | Complete SD image: 2,077,501,801 bytes compressed; 8,859,418,624 bytes expanded. |
| `libresdr-boot-files.zip` | Matching boot partition files, not a standalone system. |
| `libresdr-rev5-r5-hardware.tar.gz` | Reviewed hardware handoff and FSBL/BSP notices. |
| `release-acceptance.json` | Portable build evidence and board-validation status. |
| Source archives and package/license inventories | Exact source revisions and redistribution records. |

Use a card of at least **16 GB**. Back up the current card, write the complete
compressed image, and finish the writer's verification step. Compression does
not make verification optional. The build itself does not write a card.

**VERIFIED:** read-only e2fsck; metadata for all 205,004 rootfs paths; ARM
PYNQ/IIO imports; ARM systemd unit validation; FIT/DT AD9361 and root-ro policy;
actual FAT boot files; complete partition payloads; and full gzip decompression
compared byte-for-byte with the assembled image. Accepted r5 hardware and
previously validated kernel/IIO builds were reused; Yuri rootfs and whole-card
composition are new.

**PENDING:** cold boot, actual DHCP/direct-link SDR++ discovery, DDS/TX startup
state, ZOCL, RF reception/calibration and sustained IQ transfer on this image.
Ethernet reset MIO46 versus schematic MIO9, device speed grade, external LVDS
timing and ADI handshake CDC limits are documented in `bootkit/HARDWARE.md`.

The initial Linux and Jupyter credentials are `xilinx` / `xilinx`. Change them
before use on an untrusted network. Keep unauthenticated IIO/mDNS services on a
trusted local network. This release retains its pinned 2022-era Ubuntu base;
it is not a current security-update rollup.

## Corresponding-source delivery

The candidate includes 10 pinned Git source archives, all **885** recorded
Ubuntu source-package versions, and sources for **131** PYNQ venv distributions
(128 extra deliveries plus three covered by the main Git archives). Ubuntu
and extra Python sources are grouped into seven independent tar files, each
below 1 GiB. Package versions, provenance, checksums and installed notices are
in the source-coverage and archive manifests. The bundled SpeechRecognition
FLAC files match its supplied upstream archive, which includes FLAC source
and build instructions.

Maintainers can reproduce source collection with `make release-source-plan`,
`make release-source-fetch` and `make release-source-pack`; see
`tools/release/README.md` for the Ubuntu and Python inputs.

## 中文

这是 LibreSDR Rev.5 的首个 **Yuri 0.1.0-rc.1** 候选。整卡镜像已生成并通过
主机侧完整校验，尚未对本候选做实板冷启动。二进制资产和配套的对应源码、包清单、版权通知已放入预发布草稿；源码仓库已公开。

默认 AD9361 软件配置，保留 1R1T 硬件；DHCP 优先，直连使用 IPv4 链路本地地址，
无租约时经冲突检查增加 **192.168.1.10/24**。包含 Avahi/SDR++ 设备发现、DDS
开机归零、根分区先只读检查、**2026-12-11 00:00:00 UTC** 初始时间下限，以及
Yuri 发行身份。Jupyter 可单独停用，不影响静态 IIO 接收。

完整 `.img.gz` 约 2.08 GB，解压约 8.86 GB；使用至少 **16 GB** 的卡。先备份原卡，
写入完整压缩镜像后完成验证。启动 ZIP 不能代替整卡镜像。

本版复用已接受的 r5 硬件与既有内核/IIO 编译产物，新建 rootfs 和整卡封装。
文件系统、全部分区、实际启动文件及完整解压逐字节比较均通过；实板启动、网络发现、
接收性能和持续 IQ 传输仍待验。初始账号/密码为 `xilinx` / `xilinx`，请在不可信网络
使用前更改；IIO 服务只用于可信本地网络。

配套源码包括 10 个固定 Git 归档、885 个 Ubuntu 源版本和 131 个 PYNQ venv 包的对应来源；Ubuntu/Python 额外源码分为 7 份可独立解压的 tar，并附包清单、校验与许可证通知。显式 Make 发布入口见 `tools/release/README.zh-CN.md`。
