# Yuri 网线直连

[English](RUNTIME.md)

新镜像已内置 DHCP、IPv4LL、Avahi 和 DDS 开机归零。写卡并正常启动后接网线，在 SDR++ 的 **PlutoSDR** 接收源刷新，型号显示 **LibreSDR Rev.5 (Yuri)**。未知序列号仍保留未知，不编造。

## 地址怎么取得

`systemd-networkd` 独占管理 eth0：先获取 DHCP；没有 DHCP 时自动配置 `169.254.0.0/16` 链路本地地址，继续尝试 DHCP，与 Windows 网卡的自动 IPv4 地址互通。

IPv4LL 就绪且没有正常 IPv4 地址后，检查器通过 ARP 探测确认 **192.168.1.10** 未被占用，才附加 **192.168.1.10/24** 兼容地址。它保留 IPv4LL，不加默认网关，不提供 DHCP 服务。取得 DHCP/手工地址或网线掉线后，只撤销自己添加的兼容地址；地址冲突时保留 IPv4LL，不抢占。

检查器在开机约 15 秒后开始，此后每次结束再隔 5 秒检查；是否就绪取决于系统 DHCP/IPv4LL 协商，不承诺固定时间拿到地址。

- 直连时给电脑专用网卡配置 `192.168.1.11/24`（无网关）；通告为 `192.168.1.10` 时，仅 `169.254/16` 不够。
- 电脑已配置 `192.168.1.0/24`：可手输 `ip:192.168.1.10`。
- 支持 mDNS 的电脑：主机名 `libresdr-yuri.local`。
- Jupyter：`http://jupyter.libresdr-yuri.local`，原有入口转到 9090；也可访问 `http://<板卡地址>:9090`。
- Avahi：`_iio._tcp`，IIO TCP 30431，mDNS UDP 5353。

固定地址来自 hz12opensource 的公开 LibreSDR 固件说明，该项目自称非官方移植。Tezuka 的 `192.168.2.1` 实际用于 USB 网卡，不是 RJ45 默认地址。原始链接见英文版。

## 时间和 Yuri 标识

`release.json` 是版本与初始时间唯一源。新镜像把 fake-hwclock 种子设为 **2026-12-11 00:00:00 UTC**，只推进落后的时钟，不把之后保存的时间或已正确的时间拨回去；正常关机/定时保存和 NTP 校时继续工作。

```sh
cat /etc/os-release
cat /etc/pynq-libresdr-release
uname -a
```

显示 `PYNQ-LibreSDR 0.1.0-rc.2 (Yuri)`，底座的 `ID=pynqlinux / VERSION_ID=3.0 / UBUNTU_CODENAME=jammy` 保留。独立发行版本写入 `BUILD_ID` 和专用 release 文件。`uname -a` 自然包含主机名 `libresdr-yuri`，内核版本与模块 ABI 不伪改。

**VERIFIED｜离线：** 配置、状态切换、DDS/发现回归通过；隔离 Linux 网络中实际验证地址增删、重连和 ARP 冲突；原 fake-hwclock 脚本以假 date 命令验证时间推进与保存，不改主机时间。

**PENDING｜现场：** 冷启动、真实 DHCP 协商/网线重连、电脑发现、开机 DDS 状态及接收。网络隔离测试注入地址，不等同于实板 DHCP 或启动验收。
