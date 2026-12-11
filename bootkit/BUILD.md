# Build PYNQ-LibreSDR Yuri

[简体中文](BUILD.zh-CN.md)

Run the software build on **Ubuntu 24.04 amd64**. Keep the checkout, compiler output, and expanded ARM userspace on a native Linux filesystem; Linux source names are not all supported by Windows Git. With WSL, check free space on the Windows volume that holds the VHD as well as `df` inside Linux.

## Build a complete SD image

```bash
git clone --recurse-submodules https://github.com/sdy623/PYNQ-LibreSDR.git
cd PYNQ-LibreSDR
make help
make check-sources
make bootstrap RUN=yuri-lab01
make preflight
make import-hardware HARDWARE_ARCHIVE=/path/to/libresdr-rev5-r5-hardware.tar.gz
make image RUN=yuri-lab01 JOBS=4
```

The source repository is public. For this candidate, the hardware archive is staged with the draft release; see the release notes for asset availability. You can also rebuild hardware from the pinned HDL as described below. For an existing checkout without initialized dependencies, use `make sources`. This populates only absent submodules at their locked commits; it never resets a modified checkout. The HDL dependency has to be published before the main repository's gitlink can be fetched.

`make image` selects `ad9361` from the root `release.json`. It builds the native tools, Linux/U-Boot/ZOCL, IIO userspace, PYNQ root partition, and compressed MBR/FAT32/ext4 SD image. It does not run Vivado, access a board, or write a card. Running `make` alone displays help.

Outputs are under `dist/0.1.0-rc.1-Yuri/` by default:

- `libresdr-pynq.img.gz`: whole SD image; select directly in balenaEtcher and complete its write verification.
- `libresdr-boot-files.zip`: matching boot files only, not a standalone SD image.
- `result.json`, `artifacts.json`, `SHA256SUMS`: composition, lineage, and transfer-integrity records.

The default partitions are 256 MiB FAT32 plus 8 GiB ext4. Use a card of at least **16 GB**. Compression does not reduce the required card capacity.

### Host requirements and storage

Use `make preflight` for the exact missing tools. The host needs GNU make, Python 3.12, GCC/G++, tar, patch, rsync, wget, bc, CMake, pkg-config, dpkg-deb and working Ubuntu 24.04 package indexes. Run `make bootstrap RUN=<your-run>` once before preflight: it downloads and unpacks pinned cpio/unzip, QEMU, fakeroot and talloc packages, then builds the pinned PRoot source in a project-local prefix. It does not apt-install packages or replace system Python. Build commands automatically use that prefix. If preflight reports missing cpio/unzip, run bootstrap first.

Reserve at least **40 GiB** for a full source build, plus the pinned source checkouts. A repack of accepted components needs less. `OUT` and `ROOTFS_DIR` may be on a separate output volume; compilation and the expanded userspace should remain on native Linux storage:

```bash
make image RUN=yuri-lab02 JOBS=4 \
  CACHE="$HOME/.cache/pynq-libresdr/yuri-lab02" \
  ROOTFS_DIR=/output/yuri-lab02/rootfs \
  OUT=/output/yuri-lab02/image
```

`ROOTFS_ARCHIVE` optionally points to a cached copy of the official pinned ARM rootfs archive. Its size and digest are still checked against the lock. `BOOTKIT_HOST_TOOLS` optionally selects an already prepared local PRoot/QEMU/fakeroot prefix for direct `userspace.py` operations. Neither setting is required in a fresh build.

## Sources are build inputs, not copied vendor snapshots

`bootkit/sources.lock.json` and `.gitmodules` pin Buildroot, ADI Linux, Xilinx U-Boot, PYNQ, XRT, HDL, libiio, libad9361, pyadi-iio, and PRoot.

- Buildroot runs from its checked submodule. `local.mk` sets `LINUX_OVERRIDE_SRCDIR`, `UBOOT_OVERRIDE_SRCDIR`, and `PYNQ_ZOCL_OVERRIDE_SRCDIR`, so the selected source trees are copied into the build output before compilation.
- IIO libraries, Python bindings, PRoot, and HDL are exported with `git archive` into new build directories. Their submodule worktrees are not build directories.
- PYNQ's pinned source is the corresponding-source/reference revision for the official `jammy.arm.3.0.1` base. This recipe uses the official base's PYNQ installation rather than claiming to rebuild that base from the submodule.
- Binary rootfs, Debian packages, wheels, and tool downloads remain separately pinned. They are not represented as Git submodules.

```bash
make source-inventory
make source-archives OUT=/output/yuri-source-delivery
make legal-info RUN=yuri-lab01
```

`source-archives` creates a new `OUT/sources/` with exact Git archives and notices. `legal-info` uses Buildroot's established license/source collection for the selected build. The composed rootfs separately exports `rootfs-packages.json` (binary and source versions) and `rootfs-license-notices.tar.gz`. These inventories do not by themselves provide every Ubuntu source package; the release record states the remaining corresponding-source coverage.

## Reviewed hardware inputs

Use a matching reviewed hardware archive, or build the selected HDL on Ubuntu 22.04 with Vivado/Vitis 2022.2:

```bash
make hardware RUN=hardware-lab01 TOOLCHAIN=/path/to/Xilinx
make hardware-handoff RUN=software-lab01 HW_EXPORT=/path/to/export
```

The generated handoff remains pending review until its board constraints and lineage are accepted. Importing an archive checks its existing approval and complete files; it does not grant approval or alter the original. See [hardware build and limitations](HARDWARE.md). Software builds do not require PetaLinux.

To export an already reviewed local handoff for distribution:

```bash
make export-hardware HARDWARE_ARCHIVE=/output/libresdr-rev5-r5-hardware.tar.gz
```

The r5 archive contains only its manifest payloads, PS7 initialization sources,
FSBL/BSP notices and an explicitly labelled publication summary of the retained
review. Internal diagnostic records are not distributed. Import checks the
static hardware contract and the manifest's transfer-integrity declarations.

## Resume or repack without changing accepted inputs

Use the same `RUN` with unchanged source and configuration to resume completed stages. A source/configuration change requires a new `RUN` and new output paths. Existing outputs are preserved; there is no automatic clean/reset target. `JOBS` controls internal compilation concurrency.

If rootfs composition stopped only at the recorded metadata stage:

```bash
make resume-rootfs RUN=yuri-lab01
```

For accepted components, `package` skips compilation:

```bash
make package RUN=yuri-repack BUILD_DIR=/accepted/buildroot \
  ROOTFS_DIR=/accepted/rootfs OUT=/output/yuri-repack
```

`KEEP_RAW=1` retains the uncompressed image for explicit byte-by-byte write/readback work. The default removes only the newly generated raw image after full gzip decompression comparison passes. A read-only component view marked `reused-components.json` is accepted for compose/package and rejected for compilation.

The root Makefile is the Yuri release entry. Existing lower-level `make -C bootkit ...` and Python entry points retain their explicit profile controls; their legacy default remains `ad9363a`. When bypassing the root entry, pass `RF_PROFILE=ad9361` or `kit.py image --rf-profile ad9361` for Yuri.

## What acceptance establishes

Composition checks the kernel/ZOCL pair, saved startup policy, every target path's ownership/mode/type and hardlinks, IIO/Avahi packages and enablement, Yuri network/time/identity payloads, and read-only e2fsck. Image packaging checks the selected FIT/DT, root-ro bootargs, actual FAT boot files, both complete partition payloads, and a full gzip decompression comparison.

ARM user-mode tests execute the pinned PYNQ/IIO imports and package tools; they do not boot Zynq. Cold boot, DHCP and direct-link discovery, DDS/TX state, UHF/low-frequency reception, and sustained IQ performance require board verification. Do not mark those passed from a host build alone.

## 中文摘要

在 Ubuntu 24.04 的原生 Linux 文件系统运行根目录 `make sources`、`make preflight`，导入配对且已审查的硬件包，然后 `make image RUN=<新名称>`。根入口默认 AD9361；`release.json` 是 Yuri 版本和初始时间的唯一来源。输出为完整 `.img.gz`、启动 ZIP 和验收记录，默认需要至少 16 GB 卡。镜像构建不会写卡或操作板卡。

源码固定为真正参与构建的 submodules；PYNQ 官方 rootfs、deb、wheel 继续独立锁定。软件不需要 PetaLinux，只有硬件重编才需要 Vivado/Vitis 2022.2。新代码或参数使用新 RUN，旧产物不覆盖。完整主机验收与实板冷启动/接收分别记录，Ubuntu 对应源码包覆盖不足会明确保留在发行记录中。
