# 收集发行版对应源码

[English](README.md)

这些工具用于二进制发布准备，按完成镜像的实际包版本收集源码；不安装包，不改 APT、根分区或板卡。应作为显式发布步骤，不加入普通镜像构建。

需要 Python 3.12、`gpgv` 和 Ubuntu 公共归档密钥环。默认读取 `/usr/share/keyrings/ubuntu-archive-keyring.gpg`；Windows 可用 `--keyring` 指向该公共文件的副本。不需要签名私钥或 GitHub 凭据。

## Ubuntu 源包

从仓库根目录执行。输入必须是本次完成 rootfs 导出的 `rootfs-packages.json`，输出使用新目录：

```bash
S=tools/release
WORK=bootkit/work/release-sources
OUT=/output/yuri-sources
INVENTORY=/output/yuri/rootfs/rootfs-packages.json

python3 "$S/ubuntu_sources.py" plan --inventory "$INVENTORY" \
  --cache "$WORK/indexes" --output "$WORK/ubuntu-plan.json"
python3 "$S/resolve_launchpad.py" --plan "$WORK/ubuntu-plan.json" \
  --cache "$WORK/launchpad" --output "$WORK/ubuntu-complete.json"
```

先看计划中的 `download_bytes`、`missing_sources`、`errors`。第一步验证 Ubuntu 的 Jammy、updates、security 签名索引；第二步只为缺少的精确历史版本查询 Launchpad 官方发布记录。历史源包以官方 HTTPS 的 `.dsc` 提供源文件校验，记录中保留它与归档签名验证的区别。

```bash
python3 "$S/ubuntu_sources.py" fetch --plan "$WORK/ubuntu-complete.json" \
  --output "$OUT/ubuntu" --max-gib 5 --reserve-gib 4 --jobs 4
python3 "$S/pack_sources.py" --plan "$WORK/ubuntu-complete.json" \
  --receipt "$OUT/ubuntu/receipt.json" --pool-root "$OUT/ubuntu" \
  --output "$OUT/assets" --prefix sources-ubuntu --max-gib 1 --reserve-gib 4
```

空间预算包括下载文件、保留下载池的新归档和空闲保底。Yuri rc.1 的 Ubuntu 源文件约 4.53 GB，封装再增加约同等容量。大小或校验不符会失败；失败的 `.partial` 保留供检查，不会作为有效输入或静默覆盖。有效下载可复用，已有归档不覆盖。

每份 tar 可独立解压，包含完整源包和 `source-manifest.json`，不是切片文件。封装后逐成员核对源校验，并输出发行传输用的归档校验。内部源码本来就是压缩包，所以外层使用普通 tar。

## PYNQ 基础环境的额外 Python 包

指向完成的 ARM staging 根目录，不是主机 Python。只读取已安装元数据，不导入或运行目标代码：

```bash
python3 "$S/python_inventory.py" --root /path/to/completed/arm/rootfs \
  --output "$WORK/python-packages.json" --origins "$WORK/python-origins.json" \
  --notices "$OUT/assets/python-license-notices.tar.gz"
python3 "$S/python_sources.py" --inventory "$WORK/python-packages.json" \
  --origins "$WORK/python-origins.json" --lock bootkit/sources.lock.json \
  --cache "$WORK/python-index" --output "$WORK/python-plan.json"
python3 "$S/ubuntu_sources.py" fetch --plan "$WORK/python-plan.json" \
  --output "$OUT/python" --max-gib 0.5 --reserve-gib 4 --jobs 4
python3 "$S/pack_sources.py" --plan "$WORK/python-plan.json" \
  --receipt "$OUT/python/receipt.json" --pool-root "$OUT/python" \
  --output "$OUT/assets" --prefix sources-python --max-gib 1 --reserve-gib 4
```

计划区分 PyPI 同版本源码、已安装 VCS 提交和主 Git 依赖归档负责的三项源码。三项版本必须与 `sources.lock.json` 相符。rc.1 的两项无 PyPI sdist 包使用已核实的上游标签提交，按名称和版本共同匹配，不将新版本静默指向旧提交。

随发行版保留包清单、源码计划、通知和归档清单。本工具覆盖记录中的 Debian 包和 PYNQ venv 包，并保留每项匹配依据；PyPI 版本匹配不等于已复现构建整个官方 PYNQ base。

## 离线回归

```bash
python3 -m unittest discover -s tools/release -p 'test_*.py' -v
```

覆盖精确版本、Unicode 元数据、校验/不完整下载、空间保底、完整源包分组、锁定版本不符、通知收集和私有路径去除；无需网络或板卡。

## Make 入口

构建器直接生成 `rootfs-packages.json`；同时兼容旧的分组
`rootfs-source-packages.json`，不依赖本次私有交付脚本。

```bash
make release-source-plan SOURCE_INVENTORY=/output/yuri/rootfs/rootfs-packages.json
make release-source-fetch SOURCE_OUT=/output/yuri-corresponding-sources
make release-source-pack SOURCE_OUT=/output/yuri-corresponding-sources
```

`SOURCE_WORK` 指定计划/缓存目录，`SOURCE_PLAN` 指定已有计划；
`SOURCE_MAX_GIB` 和 `SOURCE_RESERVE_GIB` 控制下载预算与空闲保底。
额外 PYNQ venv 源码使用上面的 Python 命令。
