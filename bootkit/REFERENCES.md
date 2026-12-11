# Sources, licenses, and release contents

[简体中文](REFERENCES.zh-CN.md)

The integration code is covered by the repository's [BSD-3-Clause license](../LICENSE).
That license does not relicense the complete SD image, HDL, or upstream code.
See [NOTICE](../NOTICE) and each dependency's own license files.

## Fixed source inputs

The authoritative revisions and binary-input checks are in
[sources.lock.json](sources.lock.json), the submodule gitlinks, and the release
source inventory. Dependencies are not updated implicitly during a build.

| Component | Baseline | License scope |
|---|---|---|
| Buildroot | 2024.02.13 | GPL-2.0; individual packages retain their terms |
| ADI Linux | 5.15.36 / 2022_R2 | GPL-2.0 and per-file rules |
| Xilinx U-Boot | pinned source commit | GPL-2.0+ and per-file rules |
| PYNQ | 3.0.1 | BSD-3-Clause |
| Official ARM rootfs | jammy.arm.3.0.1 | Per-package copyright and licenses |
| XRT / ZOCL | 202210.2.13.466 | Apache-2.0; ZOCL files provide Apache-2.0 or GPL-2.0 alternatives |
| libiio | 0.24 | LGPL-2.1+ library; utilities retain their GPL notices |
| libad9361-iio | 0.2 | LGPL-2.1+ |
| pyadi-iio | 0.0.15 | ADI-specific BSD terms, including the ADI-component condition |
| LibreSDR HDL | original libresdr history plus reviewed Rev.5 fixes | Per-module ADIBSD/BSD/GPL/LGPL terms |
| PRoot | 5.3.1 | GPL-2.0+; host build helper |

The HDL is not uniformly BSD-licensed. In particular, its PLL module retains
its LGPL-3.0-or-later notice, and the top-level design retains its GPL/ADIBSD
choice. Preserve those headers and the ability to rebuild modified sources.
Vivado/Vitis installations and their licensed files are not redistributed.

## Design references, not imported board support packages

[AntSDR-PYNQ](https://github.com/MicroPhase/antsdr-pynq/tree/8468cb5f1e75211f58a1efe1fd123b60e2ce5bb1)
informed the build organization. Its root tree did not provide a general
license for the board files; those files are not copied here. E200/E310
PS7, DDR, clock, pin, XSA, bitstream, device-tree, and boot binaries are not
LibreSDR board inputs.

[Official PYNQ sdbuild](https://github.com/Xilinx/PYNQ/tree/93ddd21ab623883590a8c8b07f0b157b2855da4b/sdbuild)
provides the board-independent ARM rootfs and the XRT/ZOCL pairing. The
software build is independent of PetaLinux and does not run the upstream
host-configuration scripts.

[Tezuka](https://github.com/F5OEO/tezuka_fw/tree/49403b9899903cd740a6e0286af5f82098d51023)
provides a reference for the Buildroot boot chain and LibreSDR configuration.
This image does not copy its complete root filesystem or its Maia/NCO design.

## Binary-release source and notice set

A public binary release must include:

- Exact kernel, U-Boot, ZOCL, HDL, IIO, and other relevant source revisions,
  local patches, configuration, and build/install scripts.
- The actual rootfs binary/source package names and versions, retained
  `/usr/share/doc/*/copyright` and common-license texts, and the corresponding
  source coverage for the packages being redistributed.
- The notices for the FSBL/BSP components actually linked into the boot image.
- The release's hardware provenance, partition/payload verification record,
  and transfer-integrity checksums.

GitHub's automatic superproject ZIP does not include submodule contents.
Use a source bundle that includes the pinned dependency trees when providing
corresponding sources alongside binary assets. A rootfs download link or a
list of eight upstream repositories is not a complete source set for Ubuntu.

Source-repository readiness and binary-source coverage are separate release
checks. Do not publish unfinished binary compliance as complete, or promise
a source-offer arrangement that the maintainer has not adopted.

The optional [corresponding-source collector](../tools/release/README.md) consumes the composer package inventory and prepares exact Ubuntu/Python source assets. It is separate from `make image`.
