# PYNQ-LibreSDR — Yuri

[English (primary)](README.md)

面向 **LibreSDR Rev.5** 的独立 SD 卡系统：静态 ADI FPGA、Linux IIO、网络 SDR，
以及可选的 PYNQ/Jupyter 环境。

**0.1.0-rc.2 · Yuri** 是预发布版本。镜像文件验收与实板验收见[发行说明](RELEASE_NOTES.md#中文)，
软件基于 PYNQ 3.0.1、Ubuntu 22.04 armhf 和 ADI Linux 5.15.36。

## 接线后开始接收

1. 备份现有卡，将完整 `.img.gz` 镜像写入至少 16 GB 的 SD 卡，并完成写后验证。
   压缩镜像同样需要验证；仅含启动文件的 ZIP 不能代替整卡系统。
2. 将合适的接收信号接入 RX1，接好网线并启动板卡。先使用可信局域网。
3. 在 SDR++ 选择 PlutoSDR 接收源，刷新设备并选择 LibreSDR。板卡通过 Avahi
   通告 IIO 服务；也可以用 `ip:<板卡地址>` 明确连接。
4. 访问 `http://jupyter.libresdr-yuri.local` 打开 Jupyter，也可使用 `http://<板卡地址>:9090`。`LibreSDR.ipynb` 只检查系统，
   不会下载其他 FPGA 设计。

网口优先 DHCP；没有租约时保留 IPv4 链路本地地址并提供兼容地址 **192.168.1.10/24**。
直连电脑的专用网卡用 **192.168.1.11/24**，不填网关。板卡通告兼容地址时，只有
169.254/16 的电脑不能直接到达它。

初始 Linux 用户名和密码为 `xilinx / xilinx`，Notebook 密码为 `xilinx`。
接入不可信网络前修改两处密码。IIO 数据流和 mDNS 没有登录保护，不要直接暴露到公网。

## 本版合并的修复

- **AD9361 驱动配置**：软件 RX 范围为 70 MHz–6 GHz；实际射频器件身份和扩展频段
  接收效果仍须现场确认。保留获准的 1R1T、参考时钟和初始采样配置。
- **接收启动状态**：TX 本振关闭，四路 DDS 在 iiod 启动前归零；检查失败时不启动 iiod。
- **自动发现**：Avahi 通告 `_iio._tcp:30431`，设备名称兼容 SDR++ 和 libiio 0.24。
- **根分区检查**：先只读挂载根分区，正常检查后重挂为可写。
- **时间下限**：初始时间不早于 2026-12-11 00:00:00 UTC；更晚的保存时间和网络校时优先。
- **发行身份**：`cat /etc/os-release` 显示 Yuri；`uname -a` 保持真实内核版本，不为改名破坏模块 ABI。

Jupyter 可单独关闭，Linux IIO 与 iiod 仍能工作。IIO 占用 FPGA 时不要下载任意 PYNQ overlay。

## 构建

统一使用 **一套 Ubuntu 22.04 x86-64** 维护硬件和软件。单独重建 FPGA/PS7
需要 Vivado/Vitis 2022.2，不需要 PetaLinux。软件入口保留对已有 Ubuntu 24.04 用户的兼容，
但不要求另维护第二套系统。主机工具按各发行版构建，不能搬用另一发行版编译的缓存。源码依赖由 Git submodules 固定到明确提交。

```bash
git clone --recurse-submodules https://github.com/sdy623/PYNQ-LibreSDR.git
cd PYNQ-LibreSDR
make help
make bootstrap
make preflight
```

按[完整配方](bootkit/BUILD.zh-CN.md)导入配套硬件包，或从固定 HDL 构建，再生成新镜像。
源码和构建缓存放在 Linux 文件系统。默认只维护
`~/pynq-libresdr/userspace/rootfs/` 一棵 rootfs，版本目录链接到这棵活动树，不复制整套。
分区镜像和 raw 整卡仅用于临时封装，完整验证后只保留 `.img.gz`、小型交付文件和诊断记录。
WSL 封装必须明确承载盘的可用写入预算，见[存储与恢复](bootkit/BUILD.zh-CN.md#一棵维护树不按版本复制)。
构建入口不会写卡或操作板卡。
HDL 修复保留 [sdy623/hdl](https://github.com/sdy623/hdl) 的原始历史。

## 进一步阅读

- [构建与恢复](bootkit/BUILD.zh-CN.md)
- [运行服务与根分区](bootkit/ROOTFS.zh-CN.md)
- [硬件来源与限制](bootkit/HARDWARE.zh-CN.md)
- [源码与许可证](bootkit/REFERENCES.zh-CN.md)
- [发行元数据](release.json)

本仓库独立编写的集成代码使用 BSD-3-Clause；上游项目和系统包保留各自许可证，见 [NOTICE](NOTICE)。
