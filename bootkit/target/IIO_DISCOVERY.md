# IIO discovery: included in Yuri

Yuri images already advertise **LibreSDR Rev.5 (Yuri)** to SDR++ using Avahi `_iio._tcp` on TCP 30431. Network addressing is supplied separately by the [Yuri Ethernet policy](RUNTIME.md). This maintenance installer changes discovery only; it does not assign an IP, tune RF, load FPGA logic or change Jupyter.

## Repair an older PynqLinux/Jammy installation

Close SDR++, LibreYuriDTV and other IIO clients first. Transfer the complete offline discovery archive through your existing authenticated SSH connection, then run on the board:

```sh
work=$(mktemp -d "$HOME/libresdr-iio-fix.XXXXXX") &&
tar -xzf libresdr-iio-discovery-armhf.tar.gz -C "$work" &&
cd "$work/libresdr-iio-discovery" &&
sudo python3 install.py install
```

The installer accepts the Jammy ARMv7/32-bit armhf base, including PynqLinux 3.0 and the Yuri variant. It checks actual `os-release`, `base-files`, `libc6`, package dependencies, root filesystem health, IIO service and `ad9361-phy`. An active IIO connection or a storage error stops installation without terminating a client or repairing the filesystem. Ubuntu 22.04 armhf remains supported; an x86/WSL host is rejected.

Installation writes two configurations:

- `/etc/libiio.ini`: `hw_model=LibreSDR Rev.5 (Yuri)` and a preserved existing `hw_serial`. If absent, a newline-terminated empty serial is added. This provides the description format expected by libiio 0.24 and older SDR++ without inventing a serial or asserting an RF chip identity.
- `/etc/avahi/services/libresdr-iio.service`: `_iio._tcp`, port 30431.

Missing pinned Avahi dependencies are installed offline. Already-installed packages are not upgraded or downgraded. Package scripts cannot start services during staging; D-Bus configuration is reloaded without restarting D-Bus. Avahi and iiod restart only when needed. Sources, versions and integrity data are in the bundle manifest and [`sources.lock.json`](../sources.lock.json); package copyright files remain under `/usr/share/doc/`.

Record the printed `backup` directory under `/var/lib/libresdr/iio-discovery/`. It contains the old files, package/service state and command log. A failed installation retains this record for rollback.

## Verify locally, then on the PC

```sh
sudo python3 install.py verify
```

This requires active iiod/Avahi and checks read-only local and loopback IIO contexts, model, serial attribute presence and `ad9361-phy`. It does not tune or capture. On the PC, refresh the PlutoSDR source list or use a libiio network scan. A device's appearance proves discovery, not RF reception.

## Roll back this installer

Set `BACKUP` to the exact directory printed during installation, close IIO clients, then run:

```sh
sudo python3 install.py rollback --backup "$BACKUP"
```

Only this installation's configuration and newly added, unchanged packages are restored/removed. Later user edits, changed package versions and dependency conflicts are preserved and reported. There is no autoremove or password/network restoration. If a hard power interruption leaves `policy-rc.d.libresdr-guard.json`, preserve it and the adjacent saved policy; restore the recorded policy before retrying package operations.

## 中文摘要

Yuri 已内置发现功能，无须再装。旧 PynqLinux 3.0/Jammy armhf 的独立修复仍可使用以上命令；先关闭接收客户端。型号统一显示 `LibreSDR Rev.5 (Yuri)`，保留已有序列号，未知时留空。本安装器不改 IP、RF 或 FPGA；网络策略见[中文说明](RUNTIME.zh-CN.md)。保存实际备份路径，遇到存储错误或配置冲突停止，不跳过检查。
