# 构建 PYNQ-LibreSDR Yuri

[English (primary)](BUILD.md)

硬件和软件统一使用 **Ubuntu 22.04 amd64**。软件入口兼容已有 24.04，但不要求维护两套系统。源码、编译目录和展开的 ARM 用户态应放在原生 Linux
文件系统；Linux 源码含 Windows Git 不支持的文件名。使用 WSL 时，同时检查 Linux 的 `df`
和承载 VHD 的 Windows 卷剩余空间。

## 从零生成整卡镜像

源码仓库与 HDL 修复提交已公开；当前硬件包随预发布草稿保存，资产状态见发行说明。也可按下文从固定 HDL 重建硬件。取得配套硬件包后，使用：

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

已有但未初始化依赖的 checkout 使用 `make sources`。它只准备缺少的固定依赖，不重置修改过的
工作树。发布时先推送 HDL 修复提交，再发布引用它的主仓库，否则别人无法获取该 gitlink。

根目录 `make image` 从 `release.json` 选择 AD9361，依次构建主机工具、Linux/U-Boot/ZOCL、
IIO 用户态、PYNQ 根分区和 MBR/FAT32/ext4 压缩整卡。不会调用 Vivado、连接板卡或写卡。
只运行 `make` 时显示帮助。

默认输出 `dist/0.1.0-rc.1-Yuri/`：

- `libresdr-pynq.img.gz`：完整整卡，可直接用 balenaEtcher 写入并验证；
- `libresdr-boot-files.zip`：配套启动文件，不是独立整卡系统；
- `result.json`、`artifacts.json`、`SHA256SUMS`：封装、来源与传输完整性记录。

默认 256 MiB FAT32 加 8 GiB ext4，卡至少 **16 GB**；压缩不降低卡容量要求。

## 主机依赖与空间

用 `make preflight` 检查实际缺项。主机需要 GNU make、带 tar 安全过滤回移的 Python 3.10 或更高版本、GCC/G++、tar、patch、
rsync、wget、bc、CMake、pkg-config、dpkg-deb 及当前 Ubuntu 发行版可用的软件包索引。首次先执行
`make bootstrap RUN=<你的构建名>`：下载并解包固定 cpio/unzip、QEMU、fakeroot、talloc，
从固定源码编译 PRoot，全部放在项目局部目录。它不执行 apt 安装，也不替换系统 Python。
后续构建自动使用这一目录；若预检报告缺少 cpio/unzip，先运行 bootstrap。

22.04 选择固定 Jammy 包，24.04 保留既有 Noble 包；同一 PRoot 5.3.1 固定源码在目标主机编译。
Jammy profile 还在项目内提供 CMake、模块数据和缺少的运行库，wrapper 只给该 CMake 进程
设置私有库路径。不装全局包、不执行 deb 维护脚本、不注册 QEMU binfmt。
固定包合计约20 MiB下载、157 MiB解包，加PRoot小构建，bootstrap预留0.3 GiB；
native Buildroot host-tools 另建议3 GiB工作预算并监控承载盘，估算不是保证峰值。
Jammy 局部前缀为 `bootkit/work/host-deps/ubuntu-jammy-amd64/local`，Noble 原路径
`bootkit/work/host-deps/local` 及匹配旧回执继续有效，不互相覆盖。
不能把 Noble 主机工具当成 Jammy 可用工具：其中多个 ELF 要求 GLIBC 2.38，而 Jammy 为 2.35。

合并主机时可保留已验 ARM 内核/模块和已批准硬件作只读输入；本机执行的 host-tools 须在22.04
重建。源码语法检查和新增 profile 不等于主机运行验收：22.04 bootstrap、封装和完整镜像检查
仍须实际通过，才算迁移完成。

完整源码构建预留至少 **40 GiB**，另加固定源码 checkout。先用 `make show-config` 看实际路径。

## 一棵维护树，不按版本复制

默认目录：

```text
~/pynq-libresdr/                 DATA_DIR，维护数据，不是随意清的缓存
  userspace/rootfs/              唯一可写 ARM rootfs
  userspace/                     固定输入、IIO 编译与 ARM 检查记录
  runs/<RUN>/rootfs/              配置、overlay、kernel、元数据、树状态
    rootfs -> 活动 userspace/rootfs
~/.cache/pynq-libresdr/          可再生缓存
  buildroot/                     当前软件编译目录，跨 RUN 复用
  scratch/<RUN>/                 临时 ext4/FAT/raw；保留诊断
dist/0.1.0-rc.1-Yuri/            最终 img.gz、启动文件及小型交付记录
```

`make rootfs` 只准备维护树和版本视图，不生成 `rootfs.ext4`。
`make image` 才从同一树临时封装，不复制完整 staging。版本视图是活动内容的链接，
**不是各历史版本的冻结快照**；需要不可变旧版本时保留其完整 `.img.gz`。
可写 rootfs 不跨版本 hardlink。树中任一路径在准备后改变，封装会拒绝旧视图；用新 RUN
重新准备。目标属主和权限来自官方归档及 overlay，不能用宿主用户的 chown 代替；
需要改变目标权限时修改对应 overlay 元数据。

`DATA_DIR` / `USERSPACE_DIR` 控制维护数据位置，`CACHE` / `BUILD_DIR` 控制编译，
`SCRATCH_ROOT` 控制临时封装。OUT 可另放输出卷，ext4/FAT/raw 必须留在原生 Linux 文件系统。
不同 RUN 不再要求另一套 userspace。

### WSL 必须计入承载盘空间

默认 8 GiB rootfs、输出与 scratch 不同卷时，临时原生空间保守上限 **17.501 GiB**
（ext4、raw、FAT 加 1 GiB 余量），输出卷另需 **9.260 GiB**（即使 gzip 几乎不能压缩也足够）。
同卷则需 **25.761 GiB**。不把 sparse 节省当保证；以上不含已有树、源码及编译缓存。

WSL 的 `df` 不是 Windows 承载卷的物理空闲。先核对 VHD 所在 Windows 卷以及可复用的
VHD 已分配空间，再给出真实可用写入预算 `PACKAGING_BUDGET_GIB`。不要随意填大数字。
记录明确标为调用者给出的预算，不伪称实测；WSL 未提供预算时在构建前停止整卡目标，
同时仍检查原生文件系统及独立输出卷空间。

```bash
# 仅当实际原生写入预算至少 18 GiB，且 /output 是另有至少 9.260 GiB 的输出卷：
make image RUN=yuri-lab02 JOBS=4 PACKAGING_BUDGET_GIB=18 \
  SCRATCH_ROOT="$HOME/.cache/pynq-libresdr/scratch" OUT=/output/yuri-lab02/image
```

已有已验只读组件视图可以显式 `BUILD_DIR=...` 用于封装，不可用于编译。
旧 Buildroot 配置和生成工具可能绑定原源码及 BR2_EXTERNAL 绝对路径，不能随意 rename
到新默认目录后继续编译；旧已验基线独立保留。单树整理不等于重定位所有历史构建缓存。

`ROOTFS_ARCHIVE` 可指定已缓存的固定官方 ARM rootfs，仍检查锁定的长度和摘要。
`BOOTKIT_HOST_TOOLS` 可为直接调用 `userspace.py` 指定已准备的 PRoot/QEMU/fakeroot。
全新构建不依赖这两项，也不依赖旧工程或旧 Linux 盘。

## Submodules 真正参与构建

`sources.lock.json` 和 `.gitmodules` 固定 Buildroot、ADI Linux、Xilinx U-Boot、PYNQ、XRT、
HDL、libiio、libad9361、pyadi-iio、PRoot。

- Buildroot 直接使用固定源码，`local.mk` 将 Linux、U-Boot、ZOCL 的来源指向相应子模块；
- IIO、Python 绑定、PRoot、HDL 通过 `git archive` 导出到新构建目录，不在子模块工作树编译；
- PYNQ 子模块提供官方根分区对应版本的源码/参考，当前路线使用官方 rootfs 已安装的 PYNQ，
  不冒称重新构建了整个官方基础系统；
- rootfs、deb、wheel 等二进制输入另行固定，不伪装成 Git 子模块。

```bash
make source-inventory
make source-archives OUT=/output/yuri-source-delivery
make legal-info RUN=yuri-lab01
```

源码归档保留各固定树和通知；Buildroot `legal-info` 收集该构建的许可/源码材料。
实际 rootfs 另导出 `rootfs-packages.json` 与 `rootfs-license-notices.tar.gz`。
包清单本身不等于已交付所有 Ubuntu 对应源码，发行记录须说明实际覆盖情况。

## 硬件输入与单独重编

优先导入配对且已审查的硬件包。确需重建 FPGA/PS7 时，用 Ubuntu 22.04 和 Vivado/Vitis 2022.2：

```bash
make hardware RUN=hardware-lab01 TOOLCHAIN=/path/to/Xilinx
make hardware-handoff RUN=software-lab01 HW_EXPORT=/path/to/export
```

新硬件交接仍需审查，不自动继承旧批准。导入只检查现有审批与完整文件，不替输入授予新审批。
软件构建无需 PetaLinux。[硬件说明与限制](HARDWARE.zh-CN.md)。

导出已有、已审查的本地硬件输入：

```bash
make export-hardware HARDWARE_ARCHIVE=/output/libresdr-rev5-r5-hardware.tar.gz
```

## 续建与复用

源码、树和配置不变时用相同 RUN 复用；改变后使用新 RUN、版本视图和 OUT，不复制另一棵树。
没有自动 clean/reset；JOBS 只控制编译并发。

复用已验组件，不重编译：

```bash
make prepare-tree RUN=yuri-repack BUILD_DIR=/accepted/build-view \
  OUT=/output/yuri-repack
make package RUN=yuri-repack BUILD_DIR=/accepted/build-view \
  ROOTFS_FORMAT=tree ROOTFS_DIR="$HOME/pynq-libresdr/runs/yuri-repack/rootfs" \
  PACKAGING_BUDGET_GIB=18 OUT=/output/yuri-repack
```

预算示例仍要求独立输出卷。`compose-tree` 会把所选模块和已定 overlay 写入维护树，不是
只读导入历史快照。所有 ext4/e2fsck、FIT、分区逐字节及 gzip 检查通过、交付记录写完后，
才删除本次 scratch 的 rootfs.ext4、boot.vfat、raw.img；元数据、日志、包/许可证清单仍保留。
不会扫描清理其他 RUN 或用户目录。`KEEP_RAW=1` 明确保留 OUT 中未压缩整卡。

失败保留 scratch 和部分输出；先看 `SCRATCH_DIR/failure.json` 与对应日志。
重试换新 RUN/SCRATCH_DIR 和 OUT，可复用未变化的树视图。树已变时先生成新视图。

显式 ROOTFS_DIR 保留旧分区镜像合同；若它是新薄视图，须同时给 `ROOTFS_FORMAT=tree`。
原 `userspace.py compose` / `kit.py image --rootfs-dir ...` 仍有效，独立根分区不会被新流程清除。
旧元数据失败恢复仍可用：

```bash
make package RUN=legacy-repack BUILD_DIR=/accepted/buildroot \
  ROOTFS_DIR=/accepted/rootfs OUT=/output/legacy-repack
make resume-rootfs RUN=legacy-build ROOTFS_FORMAT=image \
  ROOTFS_DIR=/existing/incomplete-rootfs USERSPACE_DIR=/existing/userspace
```

USERSPACE_DIR 显式路径继续可用。同一 Linux 文件系统可通过 rename 加兼容 symlink 迁移维护树；
清除另存的旧副本前须验证树及元数据，配方不自动迁移或删除历史资料。

根 Makefile 是 Yuri 入口。低层 `make -C bootkit` 和原 Python 接口保留旧默认 `ad9363a`；
绕过根入口时，Yuri 必须明确传入 `RF_PROFILE=ad9361` 或 `kit.py image --rf-profile ad9361`。

## 验收范围

根分区检查内核/ZOCL、全部目标路径的属主/权限/类型/硬链接、IIO/Avahi 包与服务启用、
Yuri 网络/时间/身份及只读 e2fsck。整卡检查 FIT/DT、root-ro、FAT 启动文件、两个完整分区、
gzip 全量解压比较。

ARM 用户态测试验证 PYNQ/IIO 导入和包工具，不启动 Zynq。冷启动、DHCP/直连发现、DDS/TX 状态、
UHF/低频接收和持续 IQ 性能必须另记实板证据。
