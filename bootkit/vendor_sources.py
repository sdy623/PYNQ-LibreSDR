#!/usr/bin/env python3
"""Consume pinned Git submodules without building or editing their worktrees."""
import argparse
import json
import platform
from pathlib import Path
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parent


def entries(lock=None):
    lock = json.loads((HERE / "sources.lock.json").read_text()) if lock is None else lock
    result = {name: lock[name] for name in ("buildroot", "linux", "uboot", "pynq", "xrt", "hdl")}
    result.update(lock["iio_userspace"])
    result["proot"] = lock["host_userspace_tools"]["proot"]
    return {name: item for name, item in result.items() if isinstance(item, dict) and item.get("source_mode") == "submodule"}


def git(path, *args):
    try:
        return subprocess.check_output(["git", "-C", str(path), *args], text=True, stderr=subprocess.STDOUT).strip()
    except subprocess.CalledProcessError as error:
        raise RuntimeError(error.output.strip()) from error


def checked(name, lock=None):
    pin = entries(lock)[name]
    path = (HERE / pin["path"]).resolve()
    if not path.is_relative_to(REPO / "vendor") or not (path / ".git").exists():
        raise ValueError(f"missing pinned submodule {name}; run make sources")
    head = git(path, "rev-parse", "HEAD")
    if head != pin["commit"]:
        raise ValueError(f"{name} is at {head}, expected {pin['commit']}; preserve it and initialize a fresh clone")
    if git(path, "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError(f"modified submodule preserved: {path}")
    return path


def export(name, destination):
    """Copy the exact pinned commit into a new build tree, not its .git state."""
    source = checked(name)
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    destination.mkdir(parents=True)
    process = subprocess.Popen(["git", "-C", str(source), "archive", "--format=tar", "HEAD"], stdout=subprocess.PIPE)
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            archive.extractall(destination, filter="tar")
    finally:
        process.stdout.close()
    if process.wait():
        raise RuntimeError("git archive failed: " + name)
    return destination


def initialize(names=None):
    """Populate only absent submodules in this new release repository."""
    if platform.system() != "Linux":
        raise ValueError("initialize/build on Linux; Linux sources contain names unsupported by Windows Git")
    pins = entries()
    names = list(pins) if names is None else names
    for name in names:
        pin = pins[name]
        path = (HERE / pin["path"]).resolve()
        if not path.is_relative_to(REPO / "vendor"):
            raise ValueError("submodule path escapes vendor/: " + name)
        original = HERE / pin["path"]
        if original.is_symlink():
            raise ValueError("submodule directory must not be a symlink: " + str(original))
        # A normal non-recursive clone may create empty gitlink directories.
        # Empty is an uninitialized dependency; any other existing content is
        # checked and preserved rather than overwritten or reset.
        empty = path.is_dir() and not any(path.iterdir())
        if path.exists() and not empty:
            checked(name)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", str(path)], check=True)
        git(path, "config", "core.autocrlf", "false")
        git(path, "remote", "add", "origin", pin["git_url"])
        subprocess.run(["git", "-C", str(path), "fetch", "--depth=1", "origin", pin["commit"]], check=True)
        git(path, "switch", "--detach", "FETCH_HEAD")
        checked(name)


def source_archive(name, destination):
    """Publish corresponding source from its pinned Git object, retaining notices."""
    source = checked(name)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as stream:
        subprocess.run(["git", "-C", str(source), "archive", "--format=tar.gz",
                        "--prefix=" + name + "/", "HEAD"], stdout=stream, check=True)
    return destination


def inventory():
    return {name: dict(commit=pin["commit"], git_url=pin["git_url"],
                       path=pin["path"], license=pin.get("license", "per-file notices"))
            for name, pin in entries().items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "check", "inventory", "archives"))
    parser.add_argument("names", nargs="*")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action == "init":
        initialize(args.names or None)
    elif args.action == "check":
        for name in args.names or entries():
            checked(name)
    elif args.action == "archives":
        if args.output is None:
            parser.error("archives requires --output")
        args.output.mkdir(parents=True, exist_ok=False)
        for name in args.names or entries():
            source_archive(name, args.output / (name + "-" + entries()[name]["commit"] + ".tar.gz"))
        (args.output / "sources.json").write_text(json.dumps(inventory(), indent=2) + "\n")
    print(json.dumps(inventory(), indent=2))


if __name__ == "__main__":
    main()
