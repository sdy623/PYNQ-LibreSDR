# 构建 LibreSDR Rev.5 静态硬件

[English](HARDWARE.md)

软件镜像消费已审查的 XSA/bit/FSBL 交接包，不调用 Vivado。只有修改 FPGA 或 PS 配置时才需要 Linux 宿主上的 Vivado/Vitis **2022.2**；不需要 PetaLinux。厂商工具安装不纳入仓库。

## 使用修正后的原 HDL 历史

`vendor/hdl` 保留原 `sdy623/hdl` 历史，`libresdr-yuri-r5` 提交以 `5b9bcef97dec9202b1c5d43871a1ca2c543c0460` 为父提交，直接合入此前 r5 构建使用的六文件修复和双语说明。精确版本以 `sources.lock.json` 为准。

`hardware.py prepare` 要求子模块干净且 HEAD 与锁定版本相同，然后导出到新的独立构建目录；不会重复打 UART、PS、VIO 或 TCXO 补丁。旧 archive 模式入口在未指定 submodule 的旧锁中仍可用。

在仓库根目录执行：

```bash
make sources
make hardware RUN=rev5-hw01 TOOLCHAIN=/opt/Xilinx JOBS=4
```

将 `/opt/Xilinx` 换成包含 Vivado/Vitis/Vitis_HLS 2022.2 的实际目录。配方准备局部宿主依赖、检查工具输出，构建 ADI IP、完成实现、导出 XSA/HWH/bit，并从**同一个 XSA**生成 FSBL；已有构建目录拒绝覆盖。交接命令见 [BUILD.md](BUILD.md)。

## r5 的有效配置与证据

UART0/MIO14–15、CLG400、PS 50 MHz、MIO Bank 3.3/2.5 V、CPU 650 MHz、Ethernet MIO46、USB MIO47、关闭未接线的 SD 检测；40 MHz TCXO 和相关时钟受约束，外部参考四级同步链保留内部时序。VIO 升级须保持全部 CONFIG 值。DDR 器件/训练/板延迟、AXI、RF 数据通路和 LVDS 引脚不改；r5 的 DDR 为 525 MHz / 1 GiB，HP1/HP2 为 100 MHz。

**VERIFIED｜此前 r5 构建。** 同源 XSA/HWH/bit/PS7/FSBL 配对，内部 WNS/WHS/WPWS 为 +0.324/+0.037/+0.264 ns，无时钟及内部未约束端点均为零，VIO 的 775 个 CONFIG 值保持。新 Git 提交尚未重跑 Vivado。

硬件二进制放独立 Release 资产，源码不夹带 bit/XSA、工具或缓存。最小消费包含 XSA/HWH/bit/FSBL、配对 Linux/U-Boot DTS 和 DTB、manifest 及审查记录；同时附 PS7、构建/时序/CDC 来源、对应源码和许可证声明。

**PENDING｜现场与时序。** MIO46 与原理图 MIO9、工程 `-2` 与原理图 `-1` 的冲突保留，实物速度档未确认。外部 RX/TX LVDS min/max 延迟、板偏斜和 ADI 握手 CDC 仍待验。用户曾使用 r5 实板系统，不等于新 Yuri 镜像已完成冷启动、USB/ZOCL/IIO 或持续采集验收。

部署前保留完整卡备份；回退依赖经过验证的备份或配套旧启动文件，不能假定仍有第二张原卡。构建入口不写卡、不刷 QSPI、不操作板卡。
