#!/usr/bin/env python3
"""Build the small offline IIO discovery kit without creating a rootfs or image."""
import argparse
import gzip
import io
import json
from pathlib import Path
import tarfile

from target import iio_discovery

HERE = Path(__file__).resolve().parent


def manifest():
    pins = json.loads((HERE / "sources.lock.json").read_text())["rootfs_build_inputs"]
    return dict(schema=1, target="libresdr-iio-discovery", ubuntu="22.04", architecture="armhf",
                hw_model=iio_discovery.HW_MODEL, service_type="_iio._tcp", port=30431,
                packages=[p for p in pins if p.get("group") == "iio-discovery"])


def write_manifest(path):
    Path(path).write_text(json.dumps(manifest(), indent=2) + "\n", encoding="utf-8")


def require_package_status(text):
    installed = {p["Package"]: p for p in (iio_discovery.parse_control(x) for x in text.split("\n\n")) if "Package" in p}
    missing = iio_discovery.package_plan(manifest()["packages"], installed)
    if missing:
        raise ValueError("discovery packages missing from staging; use a new RUN with make userspace before compose: " + ", ".join(p["name"] for p in missing))


def require_staged_packages(root):
    require_package_status((Path(root) / "var/lib/dpkg/status").read_text())


def build(work, output=None):
    import userspace
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    output = Path(output).resolve() if output is not None else work / "libresdr-iio-discovery-armhf.tar.gz"
    if output.exists():
        raise FileExistsError("existing bundle preserved: " + str(output))
    data = manifest()
    userspace.fetch_inputs(work, pins=data["packages"])
    payloads = {"manifest.json": (json.dumps(data, indent=2) + "\n").encode(),
                "install.py": (HERE / "target/iio_discovery.py").read_bytes(),
                "README.md": (HERE / "target/IIO_DISCOVERY.md").read_bytes()}
    payloads.update({"inputs/" + p["filename"]: (work / "inputs" / p["filename"]).read_bytes() for p in data["packages"]})
    with output.open("xb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for name, content in sorted(payloads.items()):
                entry = tarfile.TarInfo("libresdr-iio-discovery/" + name)
                entry.size, entry.mode, entry.mtime = len(content), 0o644, 1796860800
                archive.addfile(entry, io.BytesIO(content))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    print(build(args.work_dir, args.output))


if __name__ == "__main__":
    main()
