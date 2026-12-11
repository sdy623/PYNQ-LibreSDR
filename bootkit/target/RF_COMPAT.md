# AD9361 compatibility profile

Yuri release builds select `RF_PROFILE=ad9361`. The driver exposes RX **70 MHz–6 GHz**, with the approved 1R1T configuration and existing RF clocks/initialization retained. The name is a software binding; extended-band RF performance requires board measurements.

## Legacy r6 FIT-only migration

This optional package migrates a matching older r6 installation by replacing only `/boot/image.ub`. The kernel, FPGA, BOOT.BIN, boot.scr, DDR/MIO and clocks remain unchanged. It is not required after writing the complete Yuri image.

First close every IIO client and keep a PC copy of the board's actual old `image.ub`. Transfer and unpack the generated compatibility package in a new directory. In its `libresdr-ad9361-compat` directory run:

```sh
sudo python3 -B ./install-rx-only.py install --receiver-stopped &&
sudo python3 -B ./update-boot.py install --receiver-stopped &&
sudo python3 -B ./update-boot.py verify
```

The independent DDS installer requires zero scales, powered-down TX LO and -89.75 dB TX gain. The boot updater checks the board, SD FAT mount, idle IIO clients/buffers, BOOT.BIN, boot script, kernel and complete DT properties. Unknown baselines are preserved. It backs up the board's **actual original FIT** under `/var/lib/libresdr/rf-boot/`, verifies that backup, replaces the file and reads it back. On failure it restores the actual original; an initially read-only `/boot` returns to read-only.

No command reboots the board. `verify` reports the running binding as well as the installed file; the running binding changes only after a later boot. Before rebooting a legacy image, preserve console access: a manually assigned IP may not survive reboot. A FIT-only update does not install Yuri networking.

After an authorized boot, verify Linux, root filesystem checks, IIO service, four zero DDS scales, TX LO powerdown=1 and RX `frequency_available=[70000000 1 6000000000]`. Test a known working UHF signal before evaluating extended frequencies.

## Restore the actual old FIT

Set `BACKUP` to the exact directory printed by this installation, close IIO clients and run:

```sh
sudo python3 -B ./update-boot.py rollback --receiver-stopped --backup "$BACKUP"
```

This restores the original FIT without removing the independent DDS policy or rebooting. If Linux cannot start, power off and restore the PC's saved `image.ub` to the card's FAT partition with a reader; do not format the card or change BOOT.BIN/boot.scr.

A package labelled `RECONSTRUCTED_R6_BASELINE` contains a semantic build reference reconstructed from retained r5 inputs and r6 acceptance. That reference does not replace the backup of the actual board file.

## 中文摘要

Yuri 发行镜像默认使用 AD9361 兼容绑定。以上小包仅用于匹配的旧 r6 迁移，更新 `image.ub`，不重刷整卡；完整 Yuri 镜像无需再应用。先关闭接收并把板上真实旧文件备份到电脑，三步串联执行，任何失败即停止。小包不会重启，也不安装 Yuri 网络策略。板端生效、DDS 开机状态和扩展频段性能需现场验收。
