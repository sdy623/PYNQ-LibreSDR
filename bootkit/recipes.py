#!/usr/bin/env python3
"""Small Make recipe adapter: frozen inputs, checked receipts and existing CLIs."""
import contextlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

import kit
import storage

HERE = Path(__file__).resolve().parent
HELP = """LibreSDR Rev.5 build recipes (run in Linux)

  make image RUN=my-build        Build software, rootfs and Etcher .img.gz + boot ZIP
  make kernel RUN=kernel-build   Kernel/ZOCL without a hardware handoff
  make rootfs MODE=kernel RUN=k  Prepare the maintained IIO/PYNQ tree; no ext4 copy
  make package RUN=repack BUILD_DIR=... ROOTFS_DIR=... OUT=...
                                Package already accepted components without rebuilding
  make prepare-tree RUN=... BUILD_DIR=/accepted/view  Prepare a view without recompiling
  make resume-rootfs RUN=...     Resume only an incomplete metadata-stage compose
  make test                     Run all tests with selected native build/rootfs
  make test-unit                Run host-only tests, without building dependencies
  make smoke RUN=...            Real small filesystem/FIT layout test, not board boot
  make discovery-bundle RUN=... Small offline IIO discovery tar.gz only (no image)
  make rx-only-fix RUN=...      Offline DDS-zero startup repair, no dependencies/image
  make rf-boot-fix BASELINE_DIR=... HOST_DIR=... RF_PROFILE=ad9361 RF_OUT=...
                                Repack a checked boot FIT only; keep its original kernel

  make hardware RUN=hw TOOLCHAIN=/path/to/Xilinx
                                Ubuntu 22.04: r5 build and portable export
  make hardware-handoff RUN=sw HW_EXPORT=/workspace/export
                                Ubuntu 22.04 (24.04 compatible): kernel/DTC + review bundle
  make image RUN=release HARDWARE_DIR=/reviewed/bundle
                                Consume a separately reviewed bundle; never overwrite it

Individual stages: bootstrap preflight host-tools check-inputs software userspace
                   rootfs hardware-deps hardware-probe hardware-prepare hardware-build
                   hardware-export
Variables: RUN=dev MODE=board JOBS=4 ROOTFS_SIZE=8192 (MiB), KEEP_RAW=0, RF_PROFILE=ad9363a,
           DATA_DIR, CACHE, BUILD_DIR, USERSPACE_DIR, ROOTFS_DIR, ROOTFS_FORMAT=tree,
           SCRATCH_ROOT, SCRATCH_DIR, PACKAGING_BUDGET_GIB (required for WSL images),
           OUT, HARDWARE_DIR; TOOLCHAIN, HW_DIR,
           HW_DEPS, HW_EXPORT, HANDOFF. Use make show-config to see resolved paths.
One DATA_DIR/userspace/rootfs is maintained; RUN views link to live data, not snapshots.
An explicitly supplied ROOTFS_DIR keeps the legacy partition-image contract unless
ROOTFS_FORMAT=tree is also supplied. Native scratch is removed only after acceptance.
Same RUN resumes unchanged successful stages. Changed source/config requires a new
RUN/view and OUT, not another userspace tree. Failed scratch is retained; retry with
new RUN/SCRATCH_DIR and OUT. No clean, card-write, QSPI or board-operation target.
"""


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def file_state(paths):
    result = {}
    for path in sorted(set(map(Path, paths)), key=str):
        info = path.stat()
        if not path.is_file():
            raise ValueError(f"expected file: {path}")
        state = dict(bytes=info.st_size, mtime_ns=info.st_mtime_ns)
        if path.is_symlink():
            state["link_target"] = str(path.readlink())
        result[os.path.abspath(path)] = state
    return result


def settings(environment=None):
    env = os.environ if environment is None else environment
    run = env.get("RUN", "dev")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", run):
        raise ValueError("RUN must be a simple name (letters, digits, dot, dash, underscore)")
    mode = env.get("MODE", "board")
    if mode not in ("board", "kernel"):
        raise ValueError("MODE must be board or kernel")
    keep_raw = env.get("KEEP_RAW", "0")
    if keep_raw not in ("0", "1"):
        raise ValueError("KEEP_RAW must be 0 or 1")
    rf_profile = env.get("RF_PROFILE", "ad9363a")
    if rf_profile not in ("ad9363a", "ad9361"):
        raise ValueError("RF_PROFILE must be ad9363a or ad9361")
    cache = Path(env.get("CACHE", str(Path.home() / ".cache/pynq-libresdr"))).expanduser().resolve()
    data = Path(env.get("DATA_DIR", str(Path.home() / "pynq-libresdr"))).expanduser().resolve()
    scratch = Path(env.get("SCRATCH_ROOT", str(cache / "scratch"))).expanduser().resolve()
    rootfs_format = env.get("ROOTFS_FORMAT", "image" if "ROOTFS_DIR" in env else "tree")
    if rootfs_format not in ("tree", "image"):
        raise ValueError("ROOTFS_FORMAT must be tree or image")
    defaults = dict(DATA_DIR=data, CACHE=cache, BUILD_DIR=cache / "buildroot", USERSPACE_DIR=data / "userspace",
        SCRATCH_ROOT=scratch, SCRATCH_DIR=scratch / run,
        ROOTFS_DIR=data / "runs" / run / "rootfs", OUT=HERE / "dist" / ("libresdr-rev5-pynq-3.0.1-" + run),
        HARDWARE_DIR=HERE / "inputs/hardware", HW_DIR=cache / "hardware/rev5-r5",
        HW_DEPS=cache / "hardware-host-deps", HW_EXPORT=HERE / "work" / ("hardware-" + run),
        HANDOFF=HERE / "work" / ("handoff-" + run))
    config = {key: str(Path(env.get(key, str(value))).expanduser().resolve()) for key, value in defaults.items()}
    config.update(RUN=run, MODE=mode, ROOTFS_FORMAT=rootfs_format, KEEP_RAW=keep_raw == "1", RF_PROFILE=rf_profile, JOBS=int(env.get("JOBS", "4")), ROOTFS_SIZE=int(env.get("ROOTFS_SIZE", "8192")),
                  TOOLCHAIN=str(Path(env["TOOLCHAIN"]).expanduser().resolve()) if env.get("TOOLCHAIN") else "")
    if not 1 <= config["JOBS"] <= 8 or config["ROOTFS_SIZE"] < 64:
        raise ValueError("JOBS must be 1..8; ROOTFS_SIZE must be at least 64 MiB")
    for key in ("BUILD_DIR", "USERSPACE_DIR", "HW_DIR", "TOOLCHAIN"):
        if any(c.isspace() for c in config[key]):
            raise ValueError(f"{key} must not contain whitespace (native build-tool constraint)")
    return config


@contextlib.contextmanager
def build_lock():
    import fcntl
    path = HERE / "work/recipes/build.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another Make recipe is using the shared build area; retry when it finishes")
        yield


def source_inputs(domain, config):
    if domain == "board":
        handoff = Path(config["HARDWARE_DIR"])
        manifest = read_json(handoff / "manifest.json")
        paths = [handoff / "manifest.json"]
        paths.extend(handoff / name for name in manifest.get("files", {}).values())
        record = manifest.get("approval", {}).get("record")
        if record:
            paths.append(handoff / record)
        return file_state(paths)
    names = ["Makefile", "recipes.py", "kit.py", "rf_compat.py", "vendor_sources.py", "release_info.py", "release_inventory.py", "storage.py", "sources.lock.json"]
    names += ["hardware.py", "hardware_handoff.py"] if domain == "hardware" else [
        "hostdeps.py", "userspace.py", "rootfs.py", "rootfs_metadata.py", "discovery_bundle.py", "hardware.py", "hardware_handoff.py"]
    paths = [HERE / name for name in names]
    paths.append(HERE.parent / "release.json")
    directories = ["scripts"] if domain == "hardware" else ["target", "br2-external", "boards/libresdr"]
    for directory in directories:
        paths.extend(p for p in (HERE / directory).rglob("*")
                     if p.is_file() and p.suffix.lower() not in (".md", ".pyc") and "__pycache__" not in p.parts)
    if domain == "software":
        paths += [HERE.parent / "tools/pynq-lab" / name for name in ("audit.py", "runtime.py")]
    return file_state(paths)


def freeze(config, domain):
    state = HERE / "work/recipes" / config["RUN"] / domain
    keys = dict(hardware=("RUN", "CACHE", "HW_DIR", "HW_DEPS", "HW_EXPORT"),
                software=("RUN", "DATA_DIR", "CACHE", "BUILD_DIR", "USERSPACE_DIR", "ROOTFS_DIR", "ROOTFS_FORMAT", "SCRATCH_DIR", "OUT", "ROOTFS_SIZE", "KEEP_RAW", "RF_PROFILE", "HANDOFF", "HW_EXPORT"),
                board=("RUN", "HARDWARE_DIR"))[domain]
    # JOBS changes scheduling, not output identity; changing it is safe on resume.
    snapshot = dict(config={k: config[k] for k in keys}, inputs=source_inputs(domain, config))
    record = state / "run.json"
    if record.exists() and read_json(record) != snapshot:
        raise ValueError(f"source/config changed for RUN={config['RUN']}; choose a new RUN and output paths; preserved {state}")
    if not record.exists():
        kit.save_json(record, snapshot)
    return state


def require_host(version):
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise ValueError("run these recipes on Linux amd64")
    release = platform.freedesktop_os_release()
    versions = (version,) if isinstance(version, str) else tuple(version)
    if release.get("ID") != "ubuntu" or release.get("VERSION_ID") not in versions:
        raise ValueError(f"this recipe host is Ubuntu {' or '.join(versions)} amd64")
    import hostdeps
    hostdeps.require_python()


def invoke(script, *arguments):
    kit.run([sys.executable, "-B", HERE / script, *map(str, arguments)])


def checked_receipt(record):
    receipt = read_json(record)
    if receipt.get("outputs", {}) != file_state(receipt.get("outputs", {})):
        raise ValueError(f"dependency output changed: {record}; choose a new RUN/output")
    for dependency in receipt.get("dependencies", {}):
        checked_receipt(Path(dependency))
    if receipt.get("dependencies", {}) != file_state(receipt.get("dependencies", {})):
        raise ValueError(f"dependency changed: {record}; choose a new RUN/output")
    if receipt.get("inputs", {}) != file_state(receipt.get("inputs", {})):
        raise ValueError(f"stage input changed: {record}; choose a new RUN/output")
    return receipt


def stage(state, name, action, outputs, dependencies=(), validate=None, inputs=()):
    record = state / (name + ".json")
    dependency_files = [state / (dep + ".json") for dep in dependencies]
    for dependency in dependency_files:
        checked_receipt(dependency)
    before = file_state(dependency_files)
    input_state = file_state(inputs)
    if record.exists():
        receipt = checked_receipt(record)
        if receipt["dependencies"] != before or receipt.get("inputs", {}) != input_state:
            raise ValueError(f"{name} inputs/output changed; preserve this run and choose new output paths/RUN")
        if validate:
            validate()
        print(f"REUSE {name}")
        return
    action()
    if validate:
        validate()
    produced = outputs() if callable(outputs) else outputs
    kit.save_json(record, dict(evidence="VERIFIED_RECIPE_STAGE", dependencies=before,
                              inputs=input_state, outputs=file_state(produced)))


def require_evidence(path, evidence):
    if read_json(path).get("evidence") != evidence:
        raise ValueError(f"stage lacks successful acceptance: {path}")


def guard_outputs(config, state, goals):
    """Reject unrelated/partial output directories before any costly prerequisite."""
    def accepted(output, names):
        for name in names:
            record = state / (name + ".json")
            if record.is_file() and str(output / "result.json") in read_json(record).get("outputs", {}):
                checked_receipt(record)
                return True
        return False
    out, rootfs = Path(config["OUT"]), Path(config["ROOTFS_DIR"])
    if goals & {"image", "all", "package"} and (out.exists() or out.is_symlink()) and not accepted(out, ("image", "package")):
        raise ValueError(f"existing image output preserved before building: {out}; choose a new RUN/OUT")
    if config["ROOTFS_FORMAT"] == "tree" and goals & {"image", "all", "package"}:
        scratch = Path(config["SCRATCH_DIR"])
        if (scratch.exists() or scratch.is_symlink()) and not accepted(out, ("image", "package")):
            raise ValueError(f"existing packaging scratch preserved: {scratch}; use a new RUN/SCRATCH_DIR and OUT")
        if not accepted(out, ("image", "package")):
            storage.require_native(scratch)
            storage.packaging_space(config["ROOTFS_SIZE"], scratch, out)
    if goals & {"rootfs", "prepare-tree", "image", "all"} and (rootfs.exists() or rootfs.is_symlink()) and not accepted(rootfs, ("rootfs",)):
        action = "use resume-rootfs for this RUN's recorded metadata failure" if (state / "rootfs-pending.json").exists() else "choose a new RUN/ROOTFS_DIR"
        raise ValueError(f"existing rootfs output preserved before building: {rootfs}; {action}")
    if goals & {"hardware-handoff", "handoff"}:
        require_evidence(Path(config["HW_EXPORT"]) / "export.json", "VERIFIED_PORTABLE_HARDWARE_EXPORT")
        output, record = Path(config["HANDOFF"]), state / "hardware-handoff.json"
        if (output.exists() or output.is_symlink()) and not record.is_file():
            raise ValueError(f"existing candidate handoff preserved before building: {output}; choose a new RUN/HANDOFF")


def kernel_outputs(build):
    result = read_json(build / "kernel-result.json")
    require_evidence(build / "kernel-result.json", "VERIFIED_CROSS_BUILD")
    configs = list((build / "build").glob("linux-*/.config"))
    if len(configs) != 1:
        raise ValueError("expected exactly one Linux configuration")
    return [build / "images/zImage", Path(result["zocl"]), *configs]


def host_outputs(build):
    result = [build / "host" / path for path in (
        "bin/dtc", "bin/mkimage", "bin/mtype", "bin/genimage", "bin/bootgen",
        "sbin/mke2fs", "sbin/e2fsck", "sbin/debugfs", "sbin/depmod")]
    config = (build / ".config").read_text()
    if 'BR2_GLOBAL_PATCH_DIR="' not in config or "/patches\"" not in config:
        raise ValueError("Buildroot lacks declared global patches; choose a new BUILD_DIR")
    source = build / "build/host-genimage-17/util.c"
    if source.read_text().count("char buf[256 * 1024];") != 2:
        raise ValueError("declared genimage copy-buffer patch is not applied; choose a new BUILD_DIR")
    return result + [build / ".config", source]


def preparation_outputs(work):
    # Track the prepared HDL inputs too, not just the claim in preparation.json.
    # Vivado intentionally refreshes the bundled XCI, so that generated IP
    # descriptor is covered by the existing before/after CONFIG check instead.
    sources = [p for p in (work / "hdl").rglob("*") if p.is_file() and
               (p.name == "Makefile" or p.suffix in (".v", ".sv", ".vh", ".svh", ".tcl", ".xdc", ".mk"))]
    if not sources:
        raise ValueError("prepared HDL inputs are missing")
    return [work / "preparation.json", work / "changes.patch", *sources]


def hardware_dependencies(output):
    output = kit.new_output(output)
    for name in ("downloads", "locales", "local"):
        (output / name).mkdir()
    kit.run(["localedef", "--no-archive", "-i", "en_US", "-f", "UTF-8", output / "locales/en_US.utf8"], log=output / "build.log")
    kit.run(["apt-get", "download", "libtinfo5:amd64=6.3-2ubuntu0.4"], cwd=output / "downloads", log=output / "build.log")
    package = output / "downloads/libtinfo5_6.3-2ubuntu0.4_amd64.deb"
    import hostdeps
    if not hostdeps.matches_deb(hostdeps.deb_fields(package), "libtinfo5", "6.3-2ubuntu0.4"):
        raise ValueError("hardware dependency package identity mismatch")
    kit.run(["dpkg-deb", "--extract", package, output / "local"], log=output / "build.log")
    kit.save_json(output / "result.json", dict(evidence="VERIFIED_HARDWARE_HOST_DEPS", package="libtinfo5", version="6.3-2ubuntu0.4"))


def run_recipe(name, config):
    path = lambda key: Path(config[key])
    build, user, rootfs, out = (path(k) for k in ("BUILD_DIR", "USERSPACE_DIR", "ROOTFS_DIR", "OUT"))
    jobs = config["JOBS"]
    import hostdeps
    local_tools = hostdeps.tool_paths()
    if local_tools:
        os.environ["PATH"] = ":".join(local_tools + [os.environ.get("PATH", "")])
    if name in ("test", "test-unit"):
        env = dict(os.environ)
        if name == "test":
            for required in (build / "build/linux-custom", build / "host/bin/dtc", user / "rootfs"):
                if not required.exists():
                    raise ValueError(f"integration test input missing: {required}; use test-unit before building")
            env.update(BOOTKIT_BUILD_DIR=str(build), LIBRESDR_BUILDROOT=str(build), LIBRESDR_ARM_ROOTFS=str(user / "rootfs"))
        else:
            env.pop("LIBRESDR_ARM_ROOTFS", None)
            env["BOOTKIT_UNIT_ONLY"] = "1"
        if name == "test":
            env.pop("BOOTKIT_UNIT_ONLY", None)
        kit.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", HERE / "tests", "-v"], env=env)
        return
    domain = "hardware" if name in ("hardware-deps", "hardware-probe", "hardware-prepare", "hardware", "hardware-export") else "software"
    require_host("22.04" if domain == "hardware" else ("22.04", "24.04"))
    if name in ("check-inputs", "preflight"):
        if name == "preflight":
            missing = [tool for tool in ("cmake", "pkg-config", "dpkg-deb") if not shutil.which(tool)]
            if missing:
                raise ValueError("recipe host tools missing: " + ", ".join(missing))
        args = [name] + (["--hardware-dir", path("HARDWARE_DIR")] if name == "check-inputs" else [])
        invoke("kit.py", *args)
        return
    if config["MODE"] == "kernel" and (name in ("image", "package") or set(os.environ.get("REQUESTED_GOALS", "").split()) & {"image", "all"}):
        raise ValueError("image/package requires MODE=board; kernel mode produces only a root partition")
    if name == "guard":
        guard_outputs(config, HERE / "work/recipes" / config["RUN"] / "software",
                      set(os.environ.get("REQUESTED_GOALS", "").split()))
    if domain == "hardware" and not config["TOOLCHAIN"] and set(os.environ.get("REQUESTED_GOALS", "").split()) & {"hardware", "hardware-probe", "hardware-build", "hardware-export"}:
        raise ValueError("TOOLCHAIN must name your licensed/copied Xilinx 2022.2 directory")
    state = freeze(config, domain)
    if name in ("software", "image", "package"):
        if any(c.isspace() for c in config["HARDWARE_DIR"]):
            raise ValueError("HARDWARE_DIR must not contain whitespace (Buildroot DTS list constraint)")
        freeze(config, "board")
    if name == "guard":
        return
    if name == "bootstrap":
        # The common local prefix is intentionally shared; validate its pinned
        # receipt rather than recording mutable installation mtimes per RUN.
        import userspace
        import hostdeps
        all_pins = read_json(HERE / "sources.lock.json")["host_userspace_tools"]
        profile = hostdeps.profile_key()
        pins = hostdeps.selected_pins(all_pins, profile)
        receipt = hostdeps.deps_root() / "bootstrap-result.json"
        if receipt.exists() and hostdeps.receipt_matches(read_json(receipt), all_pins, profile):
            userspace.require_tools()
            print("REUSE bootstrap (matching pinned local tools)")
        else:
            invoke("hostdeps.py", "--work-dir", path("CACHE") / "bootstrap")
        if not (state / "bootstrap.json").exists():
            kit.save_json(state / "bootstrap.json", dict(evidence="VERIFIED_RECIPE_BOOTSTRAP", pins=pins, host_profile=profile))
    elif name == "host-tools":
        stage(state, name, lambda: invoke("kit.py", "host-tools", "--jobs", jobs, "--build-dir", build), lambda: host_outputs(build), ("bootstrap",), lambda: host_outputs(build))
    elif name in ("software", "kernel"):
        args = [name, "--jobs", jobs, "--build-dir", build]
        if name == "software":
            args += ["--hardware-dir", path("HARDWARE_DIR")]
        outputs = lambda: kernel_outputs(build) + ([build / "images/libresdr.dtb", build / "images/u-boot", build / "built-board-dtb-contract.json"] if name == "software" else [])
        stage(state, name, lambda: invoke("kit.py", *args), outputs, ("host-tools",))
    elif name == "userspace":
        upstream = "kernel" if config["MODE"] == "kernel" else "software"
        def validate():
            import userspace
            userspace.validate_runtime(read_json(user / "arm-runtime.json"))
            if read_json(user / "state.json")["phase"] not in ("iio-built", "composed"):
                raise ValueError("userspace phase is incomplete")
        stage(state, name, lambda: invoke("userspace.py", "build", "--work-dir", user, "--build-dir", build, "--jobs", jobs),
              [user / "arm-runtime.json", user / "rootfs/usr/local/sbin/iiod"], (upstream,), validate)
    elif name in ("rootfs", "prepare-tree", "resume-rootfs"):
        if name == "prepare-tree" and config["ROOTFS_FORMAT"] != "tree":
            raise ValueError("prepare-tree requires ROOTFS_FORMAT=tree when an explicit ROOTFS_DIR is supplied")
        if config["ROOTFS_FORMAT"] == "tree":
            if name == "resume-rootfs":
                raise ValueError("resume-rootfs is for legacy partition metadata failures; preserve the failed tree view and use a new RUN")
            def validate_tree():
                import userspace
                userspace.check_tree_view(rootfs)
            stage(state, "rootfs", lambda: invoke("userspace.py", "compose-tree", "--work-dir", user,
                  "--build-dir", build, "--output", rootfs, "--size-mib", config["ROOTFS_SIZE"]),
                  [rootfs / p for p in ("result.json", "tree-state.json", "target-metadata.json", "static-overlay.tar", "zImage", "kernel.config")],
                  () if name == "prepare-tree" else ("userspace",), validate_tree,
                  inputs=kernel_outputs(build) + [user / "state.json", user / "arm-runtime.json"] if name == "prepare-tree" else ())
            return
        pending = state / "rootfs-pending.json"
        def action():
            dependency = file_state([state / "userspace.json"])
            if name == "resume-rootfs":
                if not pending.exists() or read_json(pending) != dict(output=str(rootfs), dependency=dependency):
                    raise ValueError("resume-rootfs requires this RUN's unchanged failed compose")
                command = "resume-compose"
            else:
                if rootfs.exists():
                    raise ValueError(f"existing rootfs output preserved: {rootfs}; use resume-rootfs for a recorded metadata failure or new RUN")
                kit.save_json(pending, dict(output=str(rootfs), dependency=dependency))
                command = "compose"
            invoke("userspace.py", command, "--work-dir", user, "--build-dir", build, "--output", rootfs, "--size-mib", config["ROOTFS_SIZE"])
        stage(state, "rootfs", action, [rootfs / p for p in ("result.json", "rootfs.ext4", "zImage", "kernel.config")], ("userspace",),
              lambda: require_evidence(rootfs / "result.json", "VERIFIED_ROOTFS_IMAGE"))
    elif name in ("image", "package"):
        tree_mode = config["ROOTFS_FORMAT"] == "tree"
        files = ("result.json", "tree-state.json", "target-metadata.json", "static-overlay.tar", "zImage", "kernel.config") if tree_mode else ("result.json", "rootfs.ext4", "zImage", "kernel.config")
        inputs = [rootfs / p for p in files]
        inputs += kernel_outputs(build) + [build / "images/libresdr.dtb", build / "images/u-boot"]
        extra = (["--keep-raw"] if config["KEEP_RAW"] else []) + ["--rf-profile", config["RF_PROFILE"]]
        if tree_mode:
            extra += ["--rootfs-tree", "--scratch-dir", path("SCRATCH_DIR")]
        outputs = [out / p for p in ("result.json", "artifacts.json", "SHA256SUMS", "libresdr-pynq.img.gz", "libresdr-boot-files.zip", "BOOT.BIN", "image.ub", "boot.scr")]
        if config["KEEP_RAW"]:
            outputs.append(out / "libresdr-pynq.img")
        def validate_image():
            require_evidence(out / "result.json", "VERIFIED_IMAGE_ASSEMBLY")
            if tree_mode:
                import userspace
                userspace.check_tree_view(rootfs)
        stage(state, name, lambda: invoke("kit.py", "image", "--build-dir", build, "--rootfs-dir", rootfs, "--output", out,
              "--hardware-dir", path("HARDWARE_DIR"), "--compress", "gzip", *extra), outputs,
              ("rootfs",) if name == "image" else (), validate_image, inputs)
    elif name == "legal-info":
        base, native = kit.configure(jobs, build)
        kit.run(base + ["legal-info"], env=kit.build_environment(), log=native / "legal-info.log")
    elif name == "smoke":
        invoke("kit.py", "smoke", "--jobs", jobs, "--build-dir", build)
    elif name == "hardware-deps":
        stage(state, name, lambda: hardware_dependencies(path("HW_DEPS")),
              lambda: [path("HW_DEPS") / "result.json", path("HW_DEPS") / "local/lib/x86_64-linux-gnu/libtinfo.so.5.9"] +
                      [p for p in (path("HW_DEPS") / "locales").rglob("*") if p.is_file()],
              validate=lambda: require_evidence(path("HW_DEPS") / "result.json", "VERIFIED_HARDWARE_HOST_DEPS"))
    elif name == "hardware-probe":
        if not config["TOOLCHAIN"]:
            raise ValueError("TOOLCHAIN must name your licensed/copied Xilinx 2022.2 directory")
        probe = path("CACHE") / "hardware/probe"
        stage(state, name, lambda: invoke("hardware.py", "probe", "--work-dir", probe, "--toolchain", path("TOOLCHAIN"), "--host-deps", path("HW_DEPS")),
              [probe / "result.json"], ("hardware-deps",), lambda: require_evidence(probe / "result.json", "VERIFIED_VENDOR_RUNTIME"),
              [path("TOOLCHAIN") / name for name in ("Vivado/2022.2/bin/vivado", "Vitis/2022.2/bin/xsct")])
    elif name == "hardware-prepare":
        stage(state, name, lambda: invoke("hardware.py", "prepare", "--work-dir", path("HW_DIR"), "--rev5-io-timing"),
              lambda: preparation_outputs(path("HW_DIR")))
    elif name == "hardware":
        stage(state, name, lambda: invoke("hardware.py", "build", "--work-dir", path("HW_DIR"), "--toolchain", path("TOOLCHAIN"), "--host-deps", path("HW_DEPS"), "--jobs", jobs),
              lambda: [path("HW_DIR") / "build-result.json"] + list((path("HW_DIR") / "export").glob("*")), ("hardware-probe", "hardware-prepare"),
              lambda: require_evidence(path("HW_DIR") / "build-result.json", "VERIFIED_HARDWARE_BUILD"))
    elif name == "hardware-export":
        import hardware_handoff
        stage(state, name, lambda: hardware_handoff.export(path("HW_DIR"), path("HW_EXPORT")),
              lambda: [p for p in path("HW_EXPORT").rglob("*") if p.is_file()], ("hardware",),
              inputs=[path("HW_DIR") / "timing-audit" / p for p in hardware_handoff.REPORTS] +
                     [path("HW_DIR") / "fsbl-build/fsbl/ps7_init.c",
                      path("HW_DIR") / "fsbl-build/fsbl/zynq_fsbl_bsp/ps7_cortexa9_0/include/xparameters.h"])
    elif name == "hardware-handoff":
        import hardware_handoff
        stage(state, name, lambda: hardware_handoff.candidate(path("HW_EXPORT"), build, path("HANDOFF")),
              lambda: [p for p in path("HANDOFF").rglob("*") if p.is_file()], ("kernel",),
              inputs=[p for p in path("HW_EXPORT").rglob("*") if p.is_file()])
    else:
        raise ValueError("unknown recipe: " + name)


def main():
    name = sys.argv[1] if len(sys.argv) == 2 else "help"
    if name == "help":
        print(HELP)
        return
    config = settings()
    if name == "show-config":
        print(json.dumps(config, indent=2))
        return
    with build_lock():
        run_recipe(name, config)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print("BLOCKED: " + str(exc), file=sys.stderr)
        sys.exit(2)
