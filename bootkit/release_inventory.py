"""Export package identities and existing notices from the composed rootfs."""
import json
from pathlib import Path
import re
import tarfile


def parse_status(text):
    result = []
    for paragraph in text.split("\n\n"):
        fields = {}
        for line in paragraph.splitlines():
            if line and not line[0].isspace() and ": " in line:
                key, value = line.split(": ", 1)
                fields[key] = value
        if fields.get("Status") != "install ok installed":
            continue
        package, version = fields["Package"], fields["Version"]
        source = fields.get("Source", package)
        match = re.fullmatch(r"([^ ]+)(?: \(([^)]+)\))?", source)
        if not match:
            raise ValueError("unexpected Debian Source field: " + source)
        result.append(dict(package=package, version=version, architecture=fields["Architecture"],
                           source=match[1], source_version=match[2] or version))
    return sorted(result, key=lambda item: (item["package"], item["architecture"]))


def export(debug, root, output):
    root, output = Path(root), Path(output)
    packages = parse_status(debug("cat /var/lib/dpkg/status").decode())
    notices = set(root.glob("usr/share/doc/*/copyright"))
    notices.update(p for p in (root / "usr/share/common-licenses").glob("*") if p.is_file() or p.is_symlink())
    notices.update(p for p in (root / "usr/local/share/doc/libresdr-iio").glob("*") if p.is_file() or p.is_symlink())
    archive = output / "rootfs-license-notices.tar.gz"
    with tarfile.open(archive, "w:gz", dereference=False) as stream:
        for path in sorted(notices):
            stream.add(path, arcname=path.relative_to(root).as_posix(), recursive=False)
    record = dict(evidence="VERIFIED_COMPOSED_ROOTFS_PACKAGE_STATUS", packages=packages,
                  notices_archive=archive.name,
                  notice_paths=[p.relative_to(root).as_posix() for p in sorted(notices)],
                  notices_source="new staging tree; retained in composed image",
                  ubuntu_corresponding_source_archive_coverage="PENDING",
                  local_source_pins="sources.lock.json; vendor submodules")
    (output / "rootfs-packages.json").write_text(json.dumps(record, indent=2) + "\n")
    return dict(installed_packages=len(packages), notices=len(notices),
                package_manifest="rootfs-packages.json", notices_archive=archive.name,
                ubuntu_corresponding_sources="PENDING")
