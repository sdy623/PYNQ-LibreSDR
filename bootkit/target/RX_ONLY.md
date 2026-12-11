# Zero DDS tones before starting IIO

Yuri includes this policy. Before each `iiod` start, four DDS scale attributes are set to zero and read back. The existing powered-down TX LO and -89.75 dB TX gain must remain unchanged; a failed check prevents iiod from starting. The policy does not tune RX, enable TX, replace FPGA logic or stop Jupyter.

## Install on an older compatible image

Close SDR++, LibreYuriDTV and other IIO clients. Copy `install-rx-only.py` to the board and run:

```sh
sudo python3 ~/install-rx-only.py install --receiver-stopped
```

Installation checks the Jammy/PynqLinux ARMv7 board and idle network/local IIO clients. It adds only:

- `/usr/local/share/libresdr/rx_only.py`
- `/etc/systemd/system/iiod.service.d/20-libresdr-rx-only.conf`

It reloads service metadata without restarting iiod or writing IIO attributes. Different existing files and symlinks are preserved. Matching files are left unchanged. The installation output gives the backup path under `/var/lib/libresdr/rx-only/`.

If a previous reboot restored nonzero DDS scales, and all receivers are closed, the explicitly approved narrow initialization can run first:

```sh
sudo python3 ~/install-rx-only.py initialize &&
sudo python3 ~/install-rx-only.py install --receiver-stopped
```

`initialize` writes only `altvoltage0..3 scale=0` on `cf-ad9361-dds-core-lpc`. It checks TX inhibition and unchanged raw/frequency values before and after; it never restores a nonzero DDS scale.

## Check a later boot

```sh
systemctl status iiod --no-pager
sudo python3 /usr/local/share/libresdr/rx_only.py verify
```

Verification reads local attributes without creating a buffer. Installation alone does not verify a cold boot or RF output power.

## Roll back configuration only

Set `BACKUP` to the exact installation backup, then run:

```sh
sudo python3 ~/install-rx-only.py rollback --backup "$BACKUP"
```

Rollback removes only this installation's unchanged files and reloads service metadata. It does not restart services or restore nonzero DDS. Removing the hook means a later boot may again fail the application's TX preflight with the driver's default DDS scales.

Build a standalone installer with `make rx-only-fix RUN=<new-run>` from `bootkit/`. Existing saved overlays retain their own resume contract; this does not silently modify archived images.

## 中文摘要

Yuri 已包含开机 DDS 归零，无须手装。旧兼容镜像先关闭全部 IIO 客户端，再安装本脚本。安装只落地两份文件并重载服务配置，不重启 iiod；初始化只把四路 DDS 幅度清零，TX 本振关闭和衰减保持。保存实际备份路径；回退只撤销配置，不恢复非零 DDS。冷启动状态仍需现场读取确认。
