"""Path-based target metadata; host device/inode numbers are only transient keys.

The persistent fakeroot database cannot identify a staging tree after WSL's
device number changes. The pinned tar metadata and the explicit overlay own
target UID/GID/mode/type. Newly installed files default to root ownership.
"""
import json
import os
import re
import stat
import subprocess
import tarfile
from pathlib import Path, PurePosixPath


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n")


def relative_name(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or any(c in name for c in "\x00\n\r"):
        raise ValueError("unsafe metadata path: " + repr(name))
    return path.as_posix()


def tar_metadata(archive):
    result = {}
    types = {tarfile.REGTYPE: stat.S_IFREG, tarfile.AREGTYPE: stat.S_IFREG,
             tarfile.LNKTYPE: stat.S_IFREG, tarfile.SYMTYPE: stat.S_IFLNK,
             tarfile.DIRTYPE: stat.S_IFDIR, tarfile.CHRTYPE: stat.S_IFCHR,
             tarfile.BLKTYPE: stat.S_IFBLK, tarfile.FIFOTYPE: stat.S_IFIFO}
    with tarfile.open(archive, "r|*") as tf:
        for member in tf:
            name = relative_name(member.name)
            if member.type not in types:
                raise ValueError("unsupported tar inode type: " + name)
            if any("xattr" in k or "acl" in k.lower() for k in member.pax_headers):
                raise ValueError("archive extended metadata needs explicit support: " + name)
            item = dict(uid=member.uid, gid=member.gid,
                        mode=types[member.type] | member.mode, rdev=0)
            if member.isdev():
                item["rdev"] = os.makedev(member.devmajor, member.devminor)
            if member.issym():
                item["target"] = member.linkname
            if member.islnk():
                item["hardlink"] = relative_name(member.linkname)
            result[name] = item
    return result


def cached_archive_metadata(work, source):
    """Reuse retained header metadata from the identified pinned base.

    A maintained tree has already been extracted from that verified archive.
    Keeping its path metadata does not require keeping or re-downloading a
    second compressed archive in every checkout. This is not a fresh digest
    check of an absent archive; provenance remains the original cache record.
    """
    cache = Path(work) / "archive-path-metadata.json"
    if not cache.exists():
        return None
    record = json.loads(cache.read_text())
    identity = record.get("source", {})
    if (identity.get("pin"), identity.get("bytes")) != (source["sha256"], source["bytes"]):
        raise ValueError("retained archive path metadata belongs to another pinned base; preserved: " + str(cache))
    paths = record.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise ValueError("retained archive path metadata is incomplete: " + str(cache))
    return paths


def archive_metadata(work, archive, pin):
    """Cache headers of an already integrity-verified input, never an inode DB."""
    archive = Path(archive)
    info = archive.stat()
    identity = dict(pin=pin, bytes=info.st_size, mtime_ns=info.st_mtime_ns)
    cache = Path(work) / "archive-path-metadata.json"
    if cache.is_file():
        previous = json.loads(cache.read_text())
        if previous.get("source") == identity:
            return previous["paths"]
    paths = tar_metadata(archive)
    save(cache, dict(source=identity, paths=paths))
    return paths


def staging_manifest(root, base, overlay):
    """Resolve every surviving path, including root, symlinks and hardlinks.

    Never follow target-absolute symlinks into the host. fakeroot intentionally
    gives the physical owner write access even to target read-only files, so
    existing archive permissions must not be inferred from physical chmod bits.
    """
    root = Path(root)
    desired = dict(base)
    desired.update(overlay)
    paths = ["."]
    def walk_error(error):
        raise error
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
        paths.extend((Path(directory) / name).relative_to(root).as_posix()
                     for name in dirs + files)
    result = {}
    for name in sorted(paths):
        relative_name(name)
        path = root / name
        physical = path.lstat()
        item = dict(desired.get(name, dict(uid=0, gid=0, mode=physical.st_mode,
                                          rdev=physical.st_rdev)))
        expected_type = stat.S_IFMT(item["mode"])
        actual_type = stat.S_IFMT(physical.st_mode)
        # fakeroot represents an unprivileged mknod as an ordinary host file.
        placeholder = expected_type in (stat.S_IFCHR, stat.S_IFBLK) and actual_type == stat.S_IFREG
        if expected_type != actual_type and not placeholder:
            raise ValueError("staging inode type differs from its source: " + name)
        if expected_type == stat.S_IFLNK:
            target = os.readlink(path)
            if "target" in item and item["target"] != target:
                raise ValueError("staging symlink differs from its source: " + name)
            item["target"] = target
        item.update(host_dev=physical.st_dev, host_ino=physical.st_ino,
                    host_nlink=physical.st_nlink)
        result[name] = item
    for name, item in result.items():
        target = item.get("hardlink")
        if target is not None:
            if target not in result or (item["host_dev"], item["host_ino"]) != (
                    result[target]["host_dev"], result[target]["host_ino"]):
                raise ValueError("archive hardlink was broken in staging: " + name)
    return result


def write_fakeroot_database(root, manifest, destination):
    """Bind path metadata to today's host inode identities, once per image."""
    records = {}
    for name, item in manifest.items():
        physical = (Path(root) / name).lstat()
        key = physical.st_dev, physical.st_ino
        if key != (item["host_dev"], item["host_ino"]):
            raise ValueError("staging changed while composing: " + name)
        values = (item["mode"], item["uid"], item["gid"], physical.st_nlink, item["rdev"])
        if key in records and records[key] != values:
            raise ValueError("conflicting metadata for one hardlinked inode: " + name)
        records[key] = values
    with Path(destination).open("x") as stream:
        for (device, inode), (mode, uid, gid, nlink, rdev) in sorted(records.items()):
            stream.write(f"dev={device:x},ino={inode},mode={mode:o},uid={uid},gid={gid},nlink={nlink},rdev={rdev}\n")


def require_regular_image(image):
    image = Path(image)
    if not stat.S_ISREG(image.lstat().st_mode) or image.is_symlink():
        raise ValueError("only a generated regular image file is accepted")
    return image


def debug_batch(host, image, commands, writable=False):
    require_regular_image(image)
    argv = [str(Path(host) / "sbin/debugfs")]
    if writable:
        argv.append("-w")
    argv += ["-f", "/dev/stdin", str(image)]
    process = subprocess.run(argv, input="\n".join(commands) + "\n", text=True,
                             encoding="utf-8", errors="surrogateescape", capture_output=True, check=True)
    # debugfs returns zero even for a failed command. Only its version banner
    # is acceptable on stderr; success is subsequently checked from the image.
    errors = [line for line in process.stderr.splitlines() if not line.startswith("debugfs ")]
    if errors:
        raise ValueError("debugfs command failed: " + "\n".join(errors))
    return process.stdout


def image_inventory(host, image):
    """Enumerate the actual whole image by inode, without path quoting or mounts."""
    pending = {2: "."}
    visited = set()
    result = {}
    while pending:
        batch, pending = pending, {}
        text = debug_batch(host, image, [f"ls -p <{inode}>" for inode in batch])
        parent = None
        for line in text.splitlines():
            marker = re.fullmatch(r"debugfs: ls -p <(\d+)>", line)
            if marker:
                inode = int(marker[1])
                parent = batch[inode]
                visited.add(inode)
                continue
            if not line.strip():
                continue
            fields = line.split("/")
            if parent is None or len(fields) != 8 or fields[0] or fields[-1]:
                raise ValueError("unexpected debugfs listing: " + repr(line))
            _, ino, mode, uid, gid, name, size, _ = fields
            if not int(ino) or name == "..":
                continue
            path = parent if name == "." else (name if parent == "." else parent + "/" + name)
            item = dict(inode=int(ino), mode=int(mode, 8), uid=int(uid), gid=int(gid))
            if path in result and result[path] != item:
                raise ValueError("inconsistent image inode: " + path)
            result[path] = item
            if name != "." and stat.S_ISDIR(item["mode"]):
                if item["inode"] in visited or item["inode"] in pending:
                    raise ValueError("directory cycle or alias in image: " + path)
                pending[item["inode"]] = path
    return result


def metadata_differences(manifest, actual):
    extras = set(actual) - set(manifest)
    # mke2fs creates an empty root-owned lost+found; no other extra is accepted.
    if extras == {"lost+found"} and all(actual["lost+found"][k] == v for k, v in
            {"mode": stat.S_IFDIR | 0o700, "uid": 0, "gid": 0}.items()):
        extras.clear()
    missing = set(manifest) - set(actual)
    if extras or missing:
        raise ValueError(f"image path inventory differs: missing={sorted(missing)[:8]}, extra={sorted(extras)[:8]}")
    differences = []
    forward, reverse = {}, {}
    for path, wanted in manifest.items():
        got = actual[path]
        if stat.S_IFMT(wanted["mode"]) != stat.S_IFMT(got["mode"]):
            raise ValueError("image inode type differs; rebuild required: " + path)
        host_key = wanted["host_dev"], wanted["host_ino"]
        inode = got["inode"]
        if forward.setdefault(host_key, inode) != inode or reverse.setdefault(inode, host_key) != host_key:
            raise ValueError("image hardlink identity differs; rebuild required: " + path)
        changed = {key: dict(expected=wanted[key], actual=got[key]) for key in ("uid", "gid", "mode")
                   if wanted[key] != got[key]}
        if changed:
            differences.append(dict(path=path, inode=inode, fields=changed))
    return differences


def verify_special_nodes(host, image, manifest, actual):
    special = {actual[path]["inode"]: (path, item) for path, item in manifest.items()
               if stat.S_IFMT(item["mode"]) in (stat.S_IFCHR, stat.S_IFBLK)}
    if not special:
        return 0
    text = debug_batch(host, image, [f"stat <{inode}>" for inode in special])
    seen = set()
    for block in text.split("debugfs: stat ")[1:]:
        inode = int(re.match(r"<(\d+)>", block)[1])
        seen.add(inode)
        path, item = special[inode]
        match = re.search(r"Device major/minor number:\s*(\d+):\s*(\d+)", block)
        if not match or (int(match[1]), int(match[2])) != (os.major(item["rdev"]), os.minor(item["rdev"])):
            raise ValueError("special inode device number differs: " + path + "; " + block)
    if seen != set(special):
        raise ValueError("debugfs omitted a special inode")
    return len(special)


def verify_image(host, image, manifest, report_dir):
    actual = image_inventory(host, image)
    differences = metadata_differences(manifest, actual)
    save(Path(report_dir) / "image-metadata.json", actual)
    save(Path(report_dir) / "metadata-differences.json", differences)
    if differences:
        raise ValueError(f"rootfs.ext4 metadata differs on {len(differences)} paths; see metadata-differences.json")
    special = verify_special_nodes(host, image, manifest, actual)
    return dict(paths=len(manifest), nonroot_paths=sum(bool(v["uid"] or v["gid"]) for v in manifest.values()),
                hardlink_paths=sum("hardlink" in v for v in manifest.values()),
                special_nodes=special, all_uid_gid_modes_types_and_hardlinks="PASS")


def repair_image(host, image, manifest, evidence_dir):
    """Repair only UID/GID/permission bits of a generated regular file.

    Type, path and hardlink errors stop before any write. Data blocks and
    directory entries are untouched. Keep the original inventory and every
    command; the caller must then run e2fsck and the normal acceptance checks.
    """
    image = require_regular_image(image)
    evidence_dir = Path(evidence_dir)
    evidence_dir.mkdir(exist_ok=False)
    actual = image_inventory(host, image)
    save(evidence_dir / "image-metadata-before.json", actual)
    save(evidence_dir / "expected-metadata.json", manifest)
    differences = metadata_differences(manifest, actual)
    verify_special_nodes(host, image, manifest, actual)
    save(evidence_dir / "differences-before.json", differences)
    changes = {}
    for diff in differences:
        for key, value in diff["fields"].items():
            changes[diff["inode"], key] = value["expected"]
    commands = [f"set_inode_field <{inode}> {field} " + (f"0{value:o}" if field == "mode" else str(value))
                for (inode, field), value in sorted(changes.items())]
    (evidence_dir / "repair.commands").write_text("\n".join(commands) + "\n")
    if commands:
        result = debug_batch(host, image, commands, writable=True)
        (evidence_dir / "repair.log").write_text(result)
    return dict(affected_paths=len(differences), inode_fields=len(commands), evidence=str(evidence_dir))
