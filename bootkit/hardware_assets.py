"""Import/export the reviewed hardware handoff without changing its approval."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
import kit
import release_info

HERE = Path(__file__).resolve().parent
R5_ID = "libresdr-rev5-r5-20261211"


def contained_file(root, name):
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or "\\" in name:
        raise ValueError("unsafe hardware payload path: " + name)
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink() or not path.is_file():
        raise ValueError("hardware payload must be an internal regular file: " + name)
    return path


def add_bytes(archive, name, data):
    member = tarfile.TarInfo(name)
    member.mode, member.mtime, member.size = 0o644, release_info.epoch(), len(data)
    archive.addfile(member, io.BytesIO(data))


def verify_integrity(root, manifest):
    """Enforce the handoff's explicit transfer-integrity declarations."""
    for name, expected in manifest.get("integrity", {}).items():
        data = contained_file(root, name).read_bytes()
        if len(data) != expected["bytes"] or hashlib.sha256(data).hexdigest() != expected["sha256"]:
            raise ValueError("hardware handoff integrity differs: " + name)


def export(source, output):
    source, output = Path(source), Path(output)
    check = kit.hardware_inputs(source)
    if check["blockers"]:
        raise ValueError(check["blockers"])
    manifest = json.loads((source / "manifest.json").read_text())
    verify_integrity(source, manifest)
    if manifest["id"] != R5_ID:
        raise ValueError("a publication review summary is required for this different hardware handoff")
    names = set(manifest["files"].values()) | {"ps7_init.c", "ps7_init.h", "ps7_init.tcl"}
    files = {name: contained_file(source, name) for name in sorted(names)}
    for name in ("README.md", "fsbl-nonspdx-notices.json", "xilinx-embeddedsw-license.txt"):
        files["notices/" + name] = contained_file(HERE / "notices/fsbl", name)
    review = ("# Publication summary of the retained r5 review\n\n"
              "This is a portable summary of the original internal review, not its raw receipt. "
              "The retained approval remains experimental image assembly only.\n\n" +
              (HERE / "boards/libresdr/R5_REVIEW.md").read_text())
    manifest["approval"]["original_record"] = manifest["approval"]["record"]
    manifest["approval"]["record"] = "R5_REVIEW.md"
    manifest["approval"]["record_kind"] = "PUBLICATION_SUMMARY_OF_RETAINED_REVIEW"
    publication = dict(schema=1, source_handoff_id=R5_ID,
                       review="R5_REVIEW.md", review_kind=manifest["approval"]["record_kind"],
                       payloads=sorted(names), notices=sorted(n for n in files if n.startswith("notices/")),
                       internal_diagnostics="NOT_DISTRIBUTED", board_test="PENDING")
    with output.open("xb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as archive:
        add_bytes(archive, "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode())
        add_bytes(archive, "R5_REVIEW.md", review.encode())
        add_bytes(archive, "PUBLICATION.json", (json.dumps(publication, indent=2) + "\n").encode())
        for name, path in sorted(files.items()):
            archive.add(path, arcname=name, recursive=False)
    return output


def unpack(archive, output):
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise FileExistsError("existing handoff preserved: " + str(output))
    with tarfile.open(archive) as stream:
        members = stream.getmembers()
        for member in members:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or "\\" in member.name or not (member.isfile() or member.isdir()):
                raise ValueError("unsafe hardware archive member: " + member.name)
        output.mkdir(parents=True)
        stream.extractall(output, members=members, filter="data")
    check = kit.hardware_inputs(output)
    if check["blockers"]:
        raise ValueError("imported handoff failed checks; retained for inspection: " + str(check["blockers"]))
    verify_integrity(output, json.loads((output / "manifest.json").read_text()))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("import", "export"))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(unpack(args.input, args.output) if args.action == "import" else export(args.input, args.output))


if __name__ == "__main__":
    main()
