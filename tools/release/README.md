# Collect release source packages

[简体中文](README.zh-CN.md)

Use these tools when preparing a binary release. They collect the source
versions recorded in the finished image; they do not install packages or
change APT, the root filesystem, or the board. Keep this as an explicit
release step, separate from the normal image build.

Requirements: Python 3.12, `gpgv`, and the Ubuntu archive public keyring. The
default keyring is `/usr/share/keyrings/ubuntu-archive-keyring.gpg`; Windows
users can pass `--keyring` to a copy of that public file. No signing key or
GitHub credential is needed.

## Ubuntu packages

Run from the repository root. Set the input to the `rootfs-packages.json`
exported from the actual finished rootfs. Use a new output directory.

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

Read `download_bytes`, `missing_sources`, and `errors` before downloading.
The first command checks the signed Jammy, updates and security indexes.
The second resolves only missing **exact versions** through Ubuntu's Launchpad
publication records. Its `.dsc` files supply the source-file checksums; these
records distinguish HTTPS source provenance from an archive signature check.

```bash
python3 "$S/ubuntu_sources.py" fetch --plan "$WORK/ubuntu-complete.json" \
  --output "$OUT/ubuntu" --max-gib 5 --reserve-gib 4 --jobs 4
python3 "$S/pack_sources.py" --plan "$WORK/ubuntu-complete.json" \
  --receipt "$OUT/ubuntu/receipt.json" --pool-root "$OUT/ubuntu" \
  --output "$OUT/assets" --prefix sources-ubuntu --max-gib 1 --reserve-gib 4
```

Budget for the downloaded files **and** the archives, plus the reserved free
space. For Yuri rc.1, the Ubuntu download is 4.53 GB; packaging retains the
download pool and adds about the same amount. Downloads with the wrong size
or checksum fail. Failed `.partial` files are retained for inspection rather
than accepted or silently replaced. Existing valid downloaded files can be
reused. Existing archive assets are never overwritten.

Each tar is independently extractable and contains complete source packages
and `source-manifest.json`. Packages are not split across assets. Packaging
checks every member against the recorded source checksum and writes archive
checksums for release transfer verification. These are ordinary tar archives;
the enclosed source tarballs are already compressed.

## Extra Python packages in the PYNQ base

Use the completed ARM staging root, not the build host's Python environment.
The inventory reads distribution metadata without importing target code.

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

The Python plan separates upstream PyPI source releases, recorded VCS commits,
and three sources delivered by the main Git dependency archives. Main-source
versions must match `sources.lock.json`. The two rc.1 packages without a PyPI
sdist use explicitly recorded upstream tag commits, keyed by both name and
version. A different version is not silently mapped to those old commits.

Retain the package inventories, source plans, notices and archive manifests
with the release. The scope is the recorded Debian packages and installed
PYNQ venv distributions; the source plans preserve the provenance used for
each match. PyPI version matching does not establish a reproducible rebuild
of the upstream PYNQ base.

## Tests

```bash
python3 -m unittest discover -s tools/release -p 'test_*.py' -v
```

Tests cover exact-version handling, Unicode metadata, checksums and partial
downloads, the storage floor, complete-package grouping, source-lock mismatch,
notice inclusion and private-path removal. They require no network or board.

## Make targets

The composer writes `rootfs-packages.json` directly. The collector accepts that
binary inventory and the older grouped `rootfs-source-packages.json` format.

```bash
make release-source-plan SOURCE_INVENTORY=/output/yuri/rootfs/rootfs-packages.json
make release-source-fetch SOURCE_OUT=/output/yuri-corresponding-sources
make release-source-pack SOURCE_OUT=/output/yuri-corresponding-sources
```

`SOURCE_WORK` selects the plan/cache directory, `SOURCE_PLAN` selects a prepared
plan, and `SOURCE_MAX_GIB` / `SOURCE_RESERVE_GIB` set download/storage limits.
Use the Python commands above to collect the extra PYNQ venv sources.
