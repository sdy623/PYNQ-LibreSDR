# 运行服务与根分区

[English (primary)](ROOTFS.md) · [快速开始](../README.zh-CN.md)

## PYNQ 可选，IIO 独立运行

访问 `http://<板卡地址>:9090` 使用 Jupyter；`LibreSDR.ipynb` 只检查系统版本和设备，
不会加载新 FPGA。只用 SDR++ 时可关闭网页环境：

```bash
sudo systemctl disable --now jupyter.service
# 需要时恢复：
sudo systemctl enable --now jupyter.service
```

iiod 不依赖 Jupyter。静态 FPGA 由启动链加载；Linux IIO 占用设备时不要调用
`Overlay.download()`。ADI DMAC 由 IIO 管理，不交给 `pynq.lib.dma.DMA`。

## 网线直连与发现

网口优先 DHCP；没有租约时使用兼容地址 `192.168.1.10/24`，并用 IPv4 链路本地地址
支持电脑自动地址直连。板卡不运行 DHCP 服务器，也不修改电脑地址。

Avahi 通告 `_iio._tcp:30431`。设备描述显示 LibreSDR Rev.5 与 Yuri；已有序列号保留，
缺少时使用空值以兼容旧 libiio/SDR++ 解析，不编造序列号。

默认主机名为 `libresdr-yuri`，支持 mDNS 的客户端可使用 `libresdr-yuri.local`。
租约变化、断线重连、地址冲突与时钟恢复细节见[运行时策略](target/RUNTIME.zh-CN.md)。

固定地址依据公开 LibreSDR 固件端口的文档。Tezuka 的 `192.168.2.1` 属于 `usb0`，
其 RJ45 默认 DHCP，不能混用这两个接口的默认值。

先使用可信局域网。IIO 数据流与 mDNS 无登录保护；初始 Linux 与 Notebook 密码均应更改。

## 时间与系统名称

根目录 `release.json` 是版本、Yuri 代号和时间下限的统一来源。
初始系统时间不早于 **2026-12-11 00:00:00 UTC**；更晚的当前时间、已保存时间或网络时间优先，
不能每次开机强制退回发行日期。

```bash
cat /etc/os-release
uname -a
```

系统发行信息显示 Yuri。内核仍是实际的 `5.15.36-libresdr-pynq`，与模块和 ZOCL 配套，
不为品牌改名破坏模块 ABI。

## 接收启动检查

设备树保持 TX 本振关闭和 89.75 dB 衰减。iiod 启动前检查该基线，将四路 DDS scale 归零并读回；
任何检查失败都不启动 iiod。初始化不会调谐 RX、启动采集缓冲或恢复非零 DDS。

板端只读检查：

```bash
systemctl status iiod --no-pager
sudo python3 /usr/local/share/libresdr/rx_only.py verify
```

AD9361 是软件驱动配置，保留原 1R1T、时钟和初始带宽；扩展频段射频性能需另外实测。

## 镜像与恢复

构建使用固定官方 PYNQ Jammy ARM 根分区，安装配套内核模块、ZOCL、IIO 库和本版策略。
保留 Ubuntu/PYNQ 软件及每个包的许可证。主机只维护
`~/pynq-libresdr/userspace/rootfs/` 一棵可编辑目录；版本目录存配置和活动链接，不是历史快照。
默认封装时才生成临时 ext4，整卡完整验收后删除本次分区/raw；失败保留现场和日志。
[存储与恢复](BUILD.zh-CN.md#一棵维护树不按版本复制)。
生成镜像前清空通用 machine-id，移除维护树内官方归档原有的通用 SSH host key；
板端启动时生成自己的 key，仓库不分发私钥。

屏蔽以下通用启动服务：`bootpy.service`、`clear_pl_statefile.service`、`resizefs.service`。
它们分别可能执行启动分区任意 Python、隐式重置 PL、重新划分 SD 分区；静态基座不沿用这些动作。
Jupyter 和独立 iiod 仍启用。

内核以 `root=/dev/mmcblk0p2 ro` 启动，根 fstab 的检查序号为 1，正常文件系统检查后重挂为可写。
FAT 启动分区通常只读。不要修复正在挂载的根分区，也不要跳过写卡工具的验证。

主机验收检查实际 ext4 文件、权限与链接、内核/模块配套、服务配置、包清单及整卡分区和压缩内容。
ARM 用户态 QEMU 可验证导入和工具，不能验证 Zynq 启动链或射频接口。
新镜像的冷启动、DHCP/直连发现、Jupyter、DDS 状态与真实接收另记实板结果。
