# 构建 PYNQ-LibreSDR Yuri

[English (primary)](BUILD.md)

软件主机使用 **Ubuntu 24.04 amd64**。源码、编译目录和展开的 ARM 用户态应放在原生 Linux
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

用 `make preflight` 检查实际缺项。主机需要 GNU make、Python 3.12、GCC/G++、tar、patch、
rsync、wget、bc、CMake、pkg-config、dpkg-deb 及可用的 Ubuntu 24.04 软件包索引。首次先执行
`make bootstrap RUN=<你的构建名>`：下载并解包固定 cpio/unzip、QEMU、fakeroot、talloc，
从固定源码编译 PRoot，全部放在项目局部目录。它不执行 apt 安装，也不替换系统 Python。
后续构建自动使用这一目录；若预检报告缺少 cpio/unzip，先运行 bootstrap。

完整源码构建预留至少 **40 GiB**，另加固定源码 checkout；复用已验组件重新封装占用更少。
编译和展开的用户态留在 Linux 存储，较大的根分区/镜像可以另选输出卷：

```bash
make image RUN=yuri-lab02 JOBS=4 \
  CACHE="$HOME/.cache/pynq-libresdr/yuri-lab02" \
  ROOTFS_DIR=/output/yuri-lab02/rootfs \
  OUT=/output/yuri-lab02/image
```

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

源码/配置不变时用相同 `RUN` 续建；发生变化则选新的 `RUN` 和输出目录。
没有自动 clean/reset，旧产物保留。`JOBS` 控制内部编译并发。

仅在记录表明根分区停在元数据阶段时：

```bash
make resume-rootfs RUN=yuri-lab01
```

复用已验组件而不重新编译：

```bash
make package RUN=yuri-repack BUILD_DIR=/accepted/buildroot \
  ROOTFS_DIR=/accepted/rootfs OUT=/output/yuri-repack
```

`KEEP_RAW=1` 同时保留未压缩整卡。默认只在 gzip 全量解压比较通过后移除本轮新生成的 raw。
标有 `reused-components.json` 的只读组件视图可用于 compose/package，不可用于编译。

根 Makefile 是 Yuri 入口。低层 `make -C bootkit` 和原 Python 接口保留旧默认 `ad9363a`；
绕过根入口时，Yuri 必须明确传入 `RF_PROFILE=ad9361` 或 `kit.py image --rf-profile ad9361`。

## 验收范围

根分区检查内核/ZOCL、全部目标路径的属主/权限/类型/硬链接、IIO/Avahi 包与服务启用、
Yuri 网络/时间/身份及只读 e2fsck。整卡检查 FIT/DT、root-ro、FAT 启动文件、两个完整分区、
gzip 全量解压比较。

ARM 用户态测试验证 PYNQ/IIO 导入和包工具，不启动 Zynq。冷启动、DHCP/直连发现、DDS/TX 状态、
UHF/低频接收和持续 IQ 性能必须另记实板证据。
