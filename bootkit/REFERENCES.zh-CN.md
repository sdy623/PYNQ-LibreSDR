# 源码、许可证与发行内容

[English (primary)](REFERENCES.md)

仓库根 BSD-3-Clause 仅适用于独立编写的集成、构建、测试和文档代码。
它不将整个 SD 镜像、HDL 或上游代码改为 BSD；各组件保留自己的版权和许可证，见 [NOTICE](../NOTICE)。

## 固定来源

`sources.lock.json`、submodule gitlinks 与发行源码清单记录实际版本。构建不跟随浮动分支：

| 组件 | 版本 | 许可要点 |
|---|---|---|
| Buildroot | 2024.02.13 | GPL-2.0，包各自保留许可 |
| ADI Linux | 5.15.36 / 2022_R2 | GPL-2.0 及逐文件规则 |
| Xilinx U-Boot | 固定提交 | GPL-2.0+ 及逐文件规则 |
| PYNQ | 3.0.1 | BSD-3-Clause |
| ARM rootfs | jammy.arm.3.0.1 | 每个软件包各自的版权和许可 |
| XRT / ZOCL | 202210.2.13.466 | Apache-2.0；ZOCL 文件有 Apache-2.0 或 GPL-2.0 的选择 |
| libiio / libad9361 | 0.24 / 0.2 | 库为 LGPL-2.1+，部分工具为 GPL |
| pyadi-iio | 0.0.15 | ADI 专用 BSD 条件，包括与 ADI 器件配合使用 |
| LibreSDR HDL | 原历史加 r5 修复 | 各模块 ADIBSD/BSD/GPL/LGPL |
| PRoot | 5.3.1 | GPL-2.0+，用于主机构建 |

HDL 的 PLL 模块保留 LGPL-3.0-or-later；顶层保留 GPL/ADIBSD 的选择。
Vivado/Vitis 安装目录和许可文件不随项目分发。

AntSDR-PYNQ 仅作工程组织参考，没有复制未明确许可的板文件，也不沿用 E200/E310 的 PS7、DDR、
引脚、XSA、bit、设备树或启动二进制。官方 PYNQ 提供独立 ARM rootfs 和 XRT/ZOCL 配套关系。
Tezuka 用于启动链/板级配置对照，不整包复制其 rootfs 或 Maia/NCO 设计。固定来源链接见英文版。

## 公开二进制之前

需随发行提供：

- 实际内核、U-Boot、ZOCL、HDL、IIO 等源码版本、修改、配置及构建/安装脚本；
- 完整 rootfs 的 binary/source 包名与版本、copyright/common-license 通知及相应源码覆盖；
- 实际链接进 FSBL/BSP 的组件许可通知；
- 硬件来源、镜像验收记录和用于传输完整性的校验清单。

GitHub 自动生成的主仓库 ZIP 不含 submodule 内容。提供对应源码时，应包含固定依赖树。
只有原始 rootfs 的二进制下载地址或几个上游仓库链接，不能代替全部 Ubuntu 包的对应源码。

源码仓库就绪与二进制源码/许可材料就绪是两项检查。未完成的部分保留为待办，不以“预发布”代替。

可选的[对应源码收集配方](../tools/release/README.zh-CN.md)直接消费构建器包清单，准备固定 Ubuntu/Python 源码资产；与普通 `make image` 分开。
