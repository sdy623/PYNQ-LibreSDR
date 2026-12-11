"""Native tree views and narrowly owned packaging scratch; no disk-device APIs."""
import os
import math
import shutil
from pathlib import Path
import stat
import subprocess


def require_native(path):
    """Reject Windows/network mounts for maintained Linux data and scratch."""
    path = Path(path).resolve()
    while not path.exists():
        path = path.parent
    filesystem = subprocess.check_output(["stat", "-f", "--format=%T", path], text=True).strip()
    if filesystem not in ("ext2/ext3", "ext4", "xfs", "btrfs", "tmpfs"):
        raise ValueError(f"native Linux filesystem required, found {filesystem}: {path}")
    return filesystem


def require_disjoint(first, second):
    first, second = Path(first).resolve(), Path(second).resolve()
    if first.is_relative_to(second) or second.is_relative_to(first):
        raise ValueError(f"storage paths must be disjoint: {first}, {second}")


def tree_state(root):
    """Observe all paths without reading target-absolute links or hashing data.

    ctime/mtime and inode/size detect changed contents; metadata-only WSL device
    renumbering does not make an unchanged tree unusable. This is a concurrent
    change guard, not a cryptographic content-integrity assertion.
    """
    root = Path(root)
    paths = [root]
    def fail(error):
        raise error
    for directory, directories, files in os.walk(root, followlinks=False, onerror=fail):
        paths.extend(Path(directory) / name for name in directories + files)
    result = {}
    for path in paths:
        info = path.lstat()
        item = dict(mode=info.st_mode, ino=info.st_ino, nlink=info.st_nlink,
                    size=info.st_size, mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns)
        if path.is_symlink():
            item["link"] = os.readlink(path)
        result[path.relative_to(root).as_posix()] = item
    return result


def check_tree_state(root, expected):
    actual = tree_state(root)
    if actual != expected:
        differences = [name for name in sorted(set(actual) | set(expected))
                       if actual.get(name) != expected.get(name)]
        raise ValueError("active rootfs changed; prepare a new RUN/view: " + ", ".join(differences[:8]))


def remove_generated(directory, names):
    """Only explicit regular files directly inside this call's fresh directory.

    Callers must have exclusively created directory with new_output; this is
    intentionally not a public cleanup command and never recurses.
    """
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError("scratch directory became a symlink; cleanup refused")
    root = directory.resolve(strict=True)
    paths = []
    for name in names:
        if Path(name).name != name:
            raise ValueError("cleanup accepts only direct generated filenames")
        path = root / name
        if path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"generated file is no longer a regular file: {path}")
        paths.append(path)
    for path in paths:
        path.unlink()


def existing_parent(path):
    path = Path(path).resolve()
    while not path.exists():
        path = path.parent
    return path


def packaging_space(size_mib, scratch, output, budget_gib=None):
    """Conservative capacity; sparse allocation is a saving, not a prerequisite.

    WSL df only describes its virtual filesystem. The caller supplies an
    explicit native-write budget after checking the actual VHD backing volume
    and reusable allocated VHD blocks. This value is never labelled measured.
    """
    scratch, output = existing_parent(scratch), existing_parent(output)
    root_bytes = size_mib * 1024**2
    fat_bytes, reserve = 256 * 1024**2, 1024**3
    raw_bytes = root_bytes + fat_bytes + 1024**2
    # zlib's conservative compressBound-sized allowance for incompressible data.
    gzip_bound = raw_bytes + raw_bytes // 1000 + 65536
    native_required = root_bytes + raw_bytes + fat_bytes + reserve
    same_volume = scratch.stat().st_dev == output.stat().st_dev
    if same_volume:
        native_required += gzip_bound
    output_required = 0 if same_volume else gzip_bound + reserve
    wsl = 'microsoft' in Path('/proc/sys/kernel/osrelease').read_text().lower()
    supplied = os.environ.get('PACKAGING_BUDGET_GIB') if budget_gib is None else budget_gib
    budget = None
    if supplied is not None:
        value = float(supplied)
        if not math.isfinite(value) or value <= 0:
            raise ValueError('PACKAGING_BUDGET_GIB must be a finite positive number')
        budget = int(value * 1024**3)
    report = dict(evidence='CALCULATED_PACKAGING_CAPACITY', sparse_savings_assumed=False,
                  native_required_bytes=native_required, output_required_bytes=output_required,
                  virtual_free_bytes=shutil.disk_usage(scratch).free,
                  output_free_bytes=shutil.disk_usage(output).free,
                  wsl=wsl, caller_native_write_budget_bytes=budget,
                  budget_source='CALLER_ACCOUNTED_BACKING_CAPACITY' if budget is not None else None)
    if wsl and budget is None:
        raise ValueError(f'WSL backing capacity is not established by df; set PACKAGING_BUDGET_GIB after checking the VHD backing volume; native requirement {native_required / 1024**3:.3f} GiB, separate output {output_required / 1024**3:.3f} GiB')
    if budget is not None and budget < native_required:
        raise ValueError(f'PACKAGING_BUDGET_GIB is below the conservative native requirement {native_required / 1024**3:.3f} GiB')
    if report['virtual_free_bytes'] < native_required or report['output_free_bytes'] < output_required:
        raise ValueError(f'insufficient filesystem space for packaging: {report}')
    return report
