# Build kit for PYNQ-LibreSDR

Start with the repository [README](../README.md) or [简体中文说明](../README.zh-CN.md).
The root Makefile selects the Yuri release profile from `../release.json`.

- [BUILD.md](BUILD.md): host prerequisites, pinned dependencies, hardware input,
  full image build, output validation, and recovery after an interrupted build.
- [ROOTFS.md](ROOTFS.md): network discovery, system identity, time, and services.
- [HARDWARE.md](HARDWARE.md): hardware lineage, tools, and board limitations.
- [REFERENCES.md](REFERENCES.md): upstream inputs and redistribution notices.

`make -C bootkit help` exposes the lower-level stages. Its historical default
RF profile remains `ad9363a`; the release entry at the repository root selects
`ad9361` explicitly. Use the root entry for a Yuri image.

Build output is not a board test. This project does not automatically write
cards, flash QSPI, start reception, or reboot a board.
