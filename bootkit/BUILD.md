# Build PYNQ-LibreSDR Yuri

[简体中文](BUILD.zh-CN.md)

Use **Ubuntu 22.04 amd64 for both hardware and software**. Existing Ubuntu 24.04 software builds remain compatible; maintaining both distros is optional. Keep the checkout, compiler output, and expanded ARM userspace on a native Linux filesystem; Linux source names are not all supported by Windows Git. With WSL, check free space on the Windows volume that holds the VHD as well as `df` inside Linux.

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
# WSL: also supply PACKAGING_BUDGET_GIB=<accounted native-write budget>; see below.
```

The source repository is public. For this candidate, the hardware archive is staged with the draft release; see the release notes for asset availability. You can also rebuild hardware from the pinned HDL as described below. For an existing checkout without initialized dependencies, use `make sources`. This populates only absent submodules at their locked commits; it never resets a modified checkout. The HDL dependency has to be published before the main repository's gitlink can be fetched.

`make image` selects `ad9361` from the root `release.json`. It builds the native tools, Linux/U-Boot/ZOCL and IIO userspace, prepares one maintained PYNQ rootfs tree, then temporarily assembles and verifies the compressed MBR/FAT32/ext4 SD image. It does not run Vivado, access a board, or write a card. Running `make` alone displays help.

Outputs are under `dist/0.1.0-rc.1-Yuri/` by default:

- `libresdr-pynq.img.gz`: whole SD image; select directly in balenaEtcher and complete its write verification.
- `libresdr-boot-files.zip`: matching boot files only, not a standalone SD image.
- `result.json`, `artifacts.json`, `SHA256SUMS`: composition, lineage, and transfer-integrity records.

The default partitions are 256 MiB FAT32 plus 8 GiB ext4. Use a card of at least **16 GB**. Compression does not reduce the required card capacity.

### Host requirements and storage

Use `make preflight` for the exact missing tools. The host needs GNU make, security-updated Python 3.10 or newer (including tar extraction filters), GCC/G++, tar, patch, rsync, wget, bc, CMake, pkg-config, dpkg-deb and working package indexes for its own Ubuntu release. Run `make bootstrap RUN=<your-run>` once before preflight: it downloads and unpacks pinned cpio/unzip, QEMU, fakeroot and talloc packages, then builds the pinned PRoot source in a project-local prefix. It does not apt-install packages or replace system Python. Build commands automatically use that prefix. If preflight reports missing cpio/unzip, run bootstrap first.

Bootstrap selects fixed Jammy packages on 22.04 and the existing Noble pins on
24.04, while building the same pinned PRoot 5.3.1 source on that host. The Jammy
profile also supplies CMake, its module data and its missing runtime libraries
in the project-local prefix; a wrapper scopes those library paths to CMake.
It does not install global packages, run Debian maintainer scripts or register
QEMU binfmt handlers. The selected Jammy packages total about 20 MiB download
and 157 MiB unpacked, plus the small PRoot build; reserve 0.3 GiB for bootstrap.
Native Buildroot host-tools have a separate working budget (start with 3 GiB
and watch actual backing-volume use; this is an estimate, not a peak guarantee). Jammy
uses `bootkit/work/host-deps/ubuntu-jammy-amd64/local`; the legacy Noble prefix
remains `bootkit/work/host-deps/local`. An existing matching 24.04 receipt is
still reusable. The package selection does not silently reuse Noble binaries
on Jammy: several require GLIBC 2.38 while Jammy supplies 2.35.

For a host consolidation, retain the accepted ARM kernel/modules and approved
hardware as read-only inputs, but rebuild native host tools in the selected
22.04 environment. Reusing the ARM payload is different from reusing a host
executable. The 22.04 bootstrap/package execution and full-image acceptance
must pass on that host before migration is considered complete; a Python
syntax check or an added package profile does not establish that acceptance.

Reserve at least **40 GiB** for a full source build, plus the pinned source checkouts. See `make show-config` for resolved paths. A new `RUN` does not allocate a second userspace or compiler tree.

## One maintained rootfs, not a copy per version

The defaults separate maintained data from rebuildable cache:

```text
~/pynq-libresdr/                       DATA_DIR (maintained data)
  userspace/rootfs/                    one writable ARM filesystem tree
  userspace/                          pinned inputs, IIO build and ARM receipts
  runs/<RUN>/rootfs/                   overlay, kernel, metadata and tree-state records
    rootfs -> ../../../userspace/rootfs  live view, NOT a historical snapshot
~/.cache/pynq-libresdr/                CACHE (rebuildable native work)
  buildroot/                          one active software/compiler build
  scratch/<RUN>/                      temporary ext4/FAT/raw; diagnostics survive
dist/0.1.0-rc.1-Yuri/                  final .img.gz, boot files and small receipts
```

`make rootfs` prepares the tree and its view, without creating `rootfs.ext4`.
`make image` materializes a temporary partition from that tree using the saved
target ownership and mode metadata; it never copies the full tree to staging.
The writable tree is not hardlinked across versions. Preserve historical
`.img.gz` files if you need an immutable old release. A version view references
current data, and packaging refuses it if any path changed after preparation.
Use a new `RUN`/view after editing the tree or the release policy. Target
UID/GID/modes come from the pinned archive and overlay, not the host user's
ownership; update the overlay for intentional target permission changes.

The final gzip can be written to another volume; the ext4/FAT/raw scratch stays
on native Linux storage. `ROOTFS_DIR` is a small view in this default mode. Use
`DATA_DIR`, `USERSPACE_DIR`, `CACHE`, `BUILD_DIR` and `SCRATCH_ROOT` to relocate
their respective roles, not a new userspace path for every `RUN`.

### Capacity must include the WSL backing volume

For an 8 GiB root partition and a separate final-output volume, the conservative
native packaging peak is **17.501 GiB**: one ext4, one raw SD image, one FAT image
and a 1 GiB reserve. The output volume separately needs **9.260 GiB**, allowing
even incompressible gzip data and a 1 GiB reserve. If output and scratch share
a filesystem, the native requirement is **25.761 GiB**. Real sparse allocation
and compression usually use less, but acceptance does not depend on that saving.
These figures exclude the already maintained tree, compiler and source caches.

WSL `df` reports virtual capacity, not Windows backing-volume capacity. Before
packaging, check the VHD's Windows volume and any reusable allocated VHD space.
Set `PACKAGING_BUDGET_GIB` to the native write capacity you have actually accounted
for, not an arbitrary large number. The command records this as caller-supplied,
not a measured free-space result. Without this budget, WSL image packaging stops
before its build prerequisites. Native filesystem free space and separate
output free space are also checked.

```bash
# Example only when the native backing budget really is at least 18 GiB,
# and /output is a different volume with at least 9.260 GiB free:
make image RUN=yuri-lab02 JOBS=4 PACKAGING_BUDGET_GIB=18 \
  SCRATCH_ROOT="$HOME/.cache/pynq-libresdr/scratch" \
  OUT=/output/yuri-lab02/image
```

An existing accepted Buildroot component view can be selected explicitly with
`BUILD_DIR`. It remains read-only and is rejected by compilation targets.
Do not rename an arbitrary old Buildroot cache into the new default: its
configuration and generated tools may bind absolute source or `BR2_EXTERNAL`
paths. Keep such baselines separate; only the active rootfs is consolidated.
The pinned rootfs archive and Debian/wheel inputs are reused without extracting
another rootfs for each version.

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

Use the same `RUN` with unchanged source, tree and configuration to reuse
completed stages. Changed inputs require a new `RUN`, view and `OUT`, **not a
duplicate userspace tree**. Existing outputs are never overwritten. `JOBS`
controls internal compilation concurrency.

Prepare a view from already accepted components without recompiling:

```bash
make prepare-tree RUN=yuri-repack BUILD_DIR=/accepted/build-view \
  OUT=/output/yuri-repack
make package RUN=yuri-repack BUILD_DIR=/accepted/build-view \
  ROOTFS_FORMAT=tree ROOTFS_DIR="$HOME/pynq-libresdr/runs/yuri-repack/rootfs" \
  PACKAGING_BUDGET_GIB=18 OUT=/output/yuri-repack
```

The example budget assumes separate output storage as described above.
`compose-tree` installs the selected modules and saved release overlay into the
maintained tree; it is not a read-only import of a frozen release.

Only after all ext4 metadata/e2fsck, FIT, partition-payload and gzip checks and
delivery records succeed are this invocation's `rootfs.ext4`, `boot.vfat` and
raw `.img` removed. Logs, target metadata, package/license records and failure
evidence remain in `SCRATCH_DIR`. No cleanup scans other runs or user directories.
`KEEP_RAW=1` explicitly retains the raw image in `OUT` for write/readback work.

A failed attempt preserves its remaining scratch and partial output. Inspect
`SCRATCH_DIR/failure.json` and the named log. Retry with **new `RUN`/`SCRATCH_DIR`
and `OUT`**, reusing the unchanged tree view with `ROOTFS_FORMAT=tree`. If the
tree changed, prepare a new view first. Do not replace a failed artifact in place.

### Legacy partition-image entries remain available

An explicit `ROOTFS_DIR` retains the old image contract unless
`ROOTFS_FORMAT=tree` is also supplied. Direct `userspace.py compose` and
`kit.py image --rootfs-dir ...` still accept/retain the standalone root partition;
only `compose-tree`/`--rootfs-tree` opt in to the new transient-partition contract.

```bash
make package RUN=legacy-repack BUILD_DIR=/accepted/buildroot \
  ROOTFS_DIR=/accepted/rootfs OUT=/output/legacy-repack
# For that RUN's recorded legacy metadata-stage failure only:
make resume-rootfs RUN=legacy-build ROOTFS_FORMAT=image \
  ROOTFS_DIR=/existing/incomplete-rootfs USERSPACE_DIR=/existing/userspace
```

Explicit `USERSPACE_DIR` remains usable. Migrating a maintained tree on the same
Linux filesystem can use a rename plus a compatibility symlink; verify the
tree and its metadata before retiring any separate old copy. This recipe does
not migrate or delete historical rootfs data automatically.

The root Makefile is the Yuri release entry. Existing lower-level `make -C bootkit ...` and Python entry points retain their explicit profile controls; their legacy default remains `ad9363a`. When bypassing the root entry, pass `RF_PROFILE=ad9361` or `kit.py image --rf-profile ad9361` for Yuri.

## What acceptance establishes

Composition checks the kernel/ZOCL pair, saved startup policy, every target path's ownership/mode/type and hardlinks, IIO/Avahi packages and enablement, Yuri network/time/identity payloads, and read-only e2fsck. Image packaging checks the selected FIT/DT, root-ro bootargs, actual FAT boot files, both complete partition payloads, and a full gzip decompression comparison.

ARM user-mode tests execute the pinned PYNQ/IIO imports and package tools; they do not boot Zynq. Cold boot, DHCP and direct-link discovery, DDS/TX state, UHF/low-frequency reception, and sustained IQ performance require board verification. Do not mark those passed from a host build alone.

## 中文摘要

在统一的 Ubuntu 22.04 原生 Linux 文件系统运行（软件兼容已有 24.04）根目录 `make sources`、`make preflight`，导入配对且已审查的硬件包，然后 `make image RUN=<新名称>`。根入口默认 AD9361；`release.json` 是 Yuri 版本和初始时间的唯一来源。输出为完整 `.img.gz`、启动 ZIP 和验收记录，默认需要至少 16 GB 卡。镜像构建不会写卡或操作板卡。

默认维护一棵 `~/pynq-libresdr/userspace/rootfs`，RUN 目录仅为活动树视图，不是历史快照。
临时 ext4/FAT/raw 完整验证后清除，失败则保留诊断；WSL 需明确承载盘预算。
源码固定为真正参与构建的 submodules；PYNQ 官方 rootfs、deb、wheel 继续独立锁定。软件不需要 PetaLinux，只有硬件重编才需要 Vivado/Vitis 2022.2。新代码或参数使用新 RUN，旧产物不覆盖。完整主机验收与实板冷启动/接收分别记录，Ubuntu 对应源码包覆盖不足会明确保留在发行记录中。
