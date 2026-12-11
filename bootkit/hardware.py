#!/usr/bin/env python3
"""Independent, explicitly authorized LibreSDR hardware preparation."""
import argparse
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit

IDENTITY = "LibreSDR PYNQ static; hdl=5b9bcef97dec; uart0-mio14-15"
TEZUKA_IDENTITY = "LibreSDR PYNQ;hdl=5b9bcef97dec;uart0-mio14-15;clg400;tzps"
REV5_IDENTITY = "LibreSDR PYNQ;hdl=5b9bcef97dec;uart0-mio14-15;tzps;r5"


def patch_board(source, *, package_clg400=False, tezuka_ps=False, rev5_io_timing=False):
    board = Path(source) / "projects/libresdr"
    ps7 = board / "adrv9363z7020_bd.tcl"
    bd = board / "system_bd.tcl"
    old_ps7, old_bd = ps7.read_text(encoding="utf-8"), bd.read_text(encoding="utf-8")
    tezuka_ps = tezuka_ps or rev5_io_timing
    package_clg400 = package_clg400 or tezuka_ps
    replacements = []
    if tezuka_ps:
        instance = "ad_ip_instance processing_system7 sys_ps7\n"
        replacements = [
            # At 50 MHz Vivado rounds the old 666.666666 target up to 675 MHz.
            # Request 650 MHz to retain the agreed no-frequency-increase bound.
            (instance, instance + "ad_ip_parameter sys_ps7 CONFIG.PCW_CRYSTAL_PERIPHERAL_FREQMHZ 50\n"
             "ad_ip_parameter sys_ps7 CONFIG.PCW_APU_PERIPHERAL_FREQMHZ 650\n"),
            ('CONFIG.PCW_PRESET_BANK0_VOLTAGE "LVCMOS 1.8V"', 'CONFIG.PCW_PRESET_BANK0_VOLTAGE "LVCMOS 3.3V"'),
            ('CONFIG.PCW_PRESET_BANK1_VOLTAGE "LVCMOS 1.8V"', 'CONFIG.PCW_PRESET_BANK1_VOLTAGE "LVCMOS 2.5V"'),
            ('CONFIG.PCW_ENET0_RESET_IO "MIO 8"', 'CONFIG.PCW_ENET0_RESET_IO "MIO 46"'),
        ]
        if any(k in old_ps7 for k in ("CONFIG.PCW_CRYSTAL_PERIPHERAL_FREQMHZ", "CONFIG.PCW_APU_PERIPHERAL_FREQMHZ")) or any(
                old_ps7.count(before) != 1 for before, _ in replacements):
            raise ValueError("unexpected Tezuka alignment source; no files changed")
    if rev5_io_timing:
        io_replacements = [
            ('CONFIG.PCW_USB0_RESET_IO "MIO 7"', 'CONFIG.PCW_USB0_RESET_IO "MIO 47"'),
            ('CONFIG.PCW_SD0_GRP_CD_ENABLE 1', 'CONFIG.PCW_SD0_GRP_CD_ENABLE 0'),
        ]
        if any(old_ps7.count(before) != 1 for before, _ in io_replacements):
            raise ValueError("unexpected Rev.5 peripheral source; no files changed")
        replacements.extend(io_replacements)
    anchor = "ad_ip_parameter sys_ps7 CONFIG.PCW_UART0_PERIPHERAL_ENABLE 1\n"
    if old_ps7.count(anchor) != 1 or "CONFIG.PCW_UART0_UART0_IO" in old_ps7:
        raise ValueError("unexpected UART source; preserve it and review")
    rom = "sysid_gen_sys_init_file\n"
    if old_bd.count(rom) != 1:
        raise ValueError("unexpected ROM source; no source files changed")
    package = "ad_ip_parameter sys_ps7 CONFIG.PCW_PACKAGE_NAME fbg676\n"
    if package_clg400 and old_ps7.count(package) != 1:
        raise ValueError("unexpected package source; no source files changed")
    new_ps7 = old_ps7.replace(anchor, anchor +
        'ad_ip_parameter sys_ps7 CONFIG.PCW_UART0_UART0_IO "MIO 14 .. 15"\n')
    identity = IDENTITY
    if package_clg400:
        new_ps7 = new_ps7.replace(package, package.replace("fbg676", "clg400"))
        identity += "; clg400"
    for before, after in replacements:
        new_ps7 = new_ps7.replace(before, after)
    if tezuka_ps:
        identity = TEZUKA_IDENTITY
    if rev5_io_timing:
        identity = REV5_IDENTITY
    new_bd = old_bd.replace(rom, f'sysid_gen_sys_init_file "{identity}"\n')
    changes = [(ps7, old_ps7, new_ps7), (bd, old_bd, new_bd)]
    diff = ""
    for path, before, after in changes:
        relative = str(path.relative_to(source))
        diff += "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                        fromfile="a/" + relative, tofile="b/" + relative))
    for path, before, after in changes:
        path.write_text(after, encoding="utf-8")
    return diff


def patch_tcxo_timing(source):
    """Constrain the actual manual MMCM tree and mark the external PPS chain."""
    board = Path(source) / "projects/libresdr"
    project, rtl = board / "system_project.tcl", board / "include/b205_ref_pll.v"
    before_project, before_rtl = project.read_text(encoding="utf-8"), rtl.read_text(encoding="utf-8")
    anchor = '  "./ccbob_constr.xdc" \\\n'
    sync = '    reg [3:0] refsmp;'
    if before_project.count(anchor) != 1 or before_rtl.count(sync) != 1:
        raise ValueError("unexpected TCXO source; no files changed")
    target = board / "bootkit_tcxo.xdc"
    if target.exists() or "bootkit_tcxo.xdc" in before_project:
        raise FileExistsError("existing TCXO preparation preserved")
    constraint = (HERE / "scripts/tcxo.xdc").read_text(encoding="utf-8")
    changes = [
        (project, before_project, before_project.replace(anchor, anchor + '  "./bootkit_tcxo.xdc" \\\n')),
        (rtl, before_rtl, before_rtl.replace(sync, '    (* ASYNC_REG = "TRUE" *) reg [3:0] refsmp;')),
        (target, "", constraint),
    ]
    diff = ""
    for path, before, after in changes:
        relative = path.relative_to(source).as_posix()
        diff += "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                        fromfile="a/" + relative if before else "/dev/null", tofile="b/" + relative))
    for path, _, after in changes:
        path.write_text(after, encoding="utf-8")
    return diff


def patch_tool_compatibility(source):
    """Refresh only the input-only VIO revision, preserving every CONFIG value."""
    board = Path(source) / "projects/libresdr"
    project = board / "system_project.tcl"
    before = project.read_text(encoding="utf-8")
    anchor = "adi_project_run libresdr\n"
    if before.count(anchor) != 1 or "bootkit_vio_compat" in before:
        raise ValueError("unexpected project source; preserved")
    after = before.replace(anchor, "source ./bootkit_vio_compat.tcl\n" + anchor)
    helper = (HERE / "scripts/vio-compat.tcl").read_text(encoding="utf-8")
    target = board / "bootkit_vio_compat.tcl"
    if target.exists():
        raise FileExistsError(f"existing VIO helper preserved: {target}")
    target.write_text(helper, encoding="utf-8")
    project.write_text(after, encoding="utf-8")
    return "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
               fromfile="a/projects/libresdr/system_project.tcl", tofile="b/projects/libresdr/system_project.tcl")) + "".join(
               difflib.unified_diff([], helper.splitlines(True), fromfile="/dev/null",
                                   tofile="b/projects/libresdr/bootkit_vio_compat.tcl"))


def vendor_environment(toolchain, deps, work, jobs):
    toolchain, deps, work = (Path(p).as_posix() for p in (toolchain, deps, work))
    vivado, vitis, hls = (toolchain + "/" + p + "/2022.2" for p in ("Vivado", "Vitis", "Vitis_HLS"))
    return dict(HOME=work + "/home", TMPDIR=work + "/tmp",
                PATH=vivado + "/bin:" + vitis + "/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                LANG="C.UTF-8", LC_ALL="C.UTF-8", XILINX_VIVADO=vivado, XILINX_VITIS=vitis,
                XILINX_VIVADO_HLS=hls, XILINX_HLS=hls, LOCPATH=deps + "/locales",
                LD_LIBRARY_PATH=deps + "/local/lib/x86_64-linux-gnu", ADI_MAX_OOC_JOBS=str(jobs))


def check_tool_output(code, output, marker):
    # The Vivado launcher can return zero after a dynamic-loader failure.
    if code or marker not in output or any(x in output.lower() for x in (
            "error while loading shared libraries", "terminate called", "aborted", "invalid locale")):
        raise ValueError("vendor runtime probe failed; inspect the captured log")
    return True


def timing_report(text):
    """Read actual summary metrics; missing evidence is never a timing pass."""
    counts = {}
    for name in ("no_clock", "unconstrained_internal_endpoints", "no_input_delay", "no_output_delay"):
        match = re.search(r"checking " + name + r" \((\d+)\)", text)
        if not match:
            raise ValueError("incomplete timing coverage report: " + name)
        counts[name] = int(match[1])
    match = re.search(r"WNS\(ns\)[^\n]*\n\s*-+[^\n]*\n\s*([-\d.]+)\s+([-\d.]+)\s+(\d+)\s+(\d+)\s+([-\d.]+)\s+([-\d.]+)\s+(\d+)\s+(\d+)\s+([-\d.]+)\s+([-\d.]+)\s+(\d+)\s+(\d+)", text)
    if not match:
        raise ValueError("incomplete timing slack report")
    wns, whs, wpws = float(match[1]), float(match[5]), float(match[9])
    setup_failures, hold_failures, pulse_failures = (int(match[i]) for i in (3, 7, 11))
    return dict(wns_ns=wns, whs_ns=whs, wpws_ns=wpws,
                setup_failing_endpoints=setup_failures, hold_failing_endpoints=hold_failures,
                pulse_width_failing_endpoints=pulse_failures,
                coverage_counts=counts, internal_timing_pass=(min(wns, whs, wpws) >= 0
                    and setup_failures == hold_failures == pulse_failures == 0
                    and counts["no_clock"] == counts["unconstrained_internal_endpoints"] == 0))


def tool_probe(work, toolchain, deps):
    work = kit.new_output(Path(work).resolve())
    env = vendor_environment(toolchain, deps, work, 1)
    for key in ("HOME", "TMPDIR"):
        Path(env[key]).mkdir()
    checks = {}
    for name, exe, args, marker in (
            ("vivado", "Vivado/2022.2/bin/vivado", ["-version"], "Vivado v2022.2"),
            ("xsct", "Vitis/2022.2/bin/xsct", ["-nodisp", "-eval", "puts [version]"], "2022.2")):
        proc = subprocess.run([Path(toolchain) / exe, *args], cwd=work, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (work / (name + ".log")).write_text(proc.stdout, encoding="utf-8")
        check_tool_output(proc.returncode, proc.stdout, marker)
        checks[name] = dict(exit_code=proc.returncode, marker=marker)
    result = dict(evidence="VERIFIED_VENDOR_RUNTIME", checks=checks, environment=env)
    kit.save_json(work / "result.json", result)
    return result


def build(work, toolchain, deps, jobs):
    work = Path(work).resolve()
    project = work / "hdl/projects/libresdr"
    if (project / "libresdr.xpr").exists() or (work / "build-result.json").exists():
        raise FileExistsError(f"existing build preserved: {work}; prepare a new output directory")
    if sys.platform != "linux":
        raise ValueError("Vivado hardware build requires Linux")
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    prep = json.loads((work / "preparation.json").read_text(encoding="utf-8"))
    env = vendor_environment(Path(toolchain).resolve(), Path(deps).resolve(), work, jobs)
    for key in ("HOME", "TMPDIR"):
        Path(env[key]).mkdir(exist_ok=True)
    result = dict(evidence="HARDWARE_BUILD_IN_PROGRESS", work=str(work), preparation=prep,
                  environment=env, cold_boot="PENDING")
    kit.save_json(work / "build-result.json", result)
    kit.save_json(HERE / "work/hardware-build-current.json", result)
    try:
        kit.run(["make", "-C", project, "lib"], env=env, log=work / "adi-ip-build.log")
        # Do not invoke the upstream 'all' target: it starts by deleting outputs.
        try:
            kit.run([env["XILINX_VIVADO"] + "/bin/vivado", "-mode", "batch", "-source", "system_project.tcl",
                     "-log", work / "vivado-project.log", "-journal", work / "vivado-project.jou"],
                    cwd=project, env=env, log=work / "project-console.log")
        finally:
            # Preserve diagnostics even when ADI rejects the final timing.
            checkpoint = project / "libresdr.runs/impl_1/system_top_routed.dcp"
            if prep.get("tcxo_timing") and checkpoint.is_file():
                audit = kit.new_output(work / "timing-audit")
                kit.run([env["XILINX_VIVADO"] + "/bin/vivado", "-mode", "batch",
                         "-source", HERE / "scripts/timing-audit.tcl", "-tclargs", checkpoint, audit],
                        cwd=audit, env=env, log=audit / "console.log")
        xsa = project / "libresdr.sdk/system_top.xsa"
        # ADI writes system_top_bad_timing.xsa instead when setup timing fails.
        if not xsa.is_file():
            raise ValueError("full board XSA missing; inspect project-console.log and timing_impl.log")
        exported = kit.new_output(work / "export")
        shutil.copyfile(xsa, exported / "system_top.xsa")
        with ZipFile(xsa) as archive:
            for name in ("system.hwh", "system_top.bit", "ps7_init.c", "ps7_init.h", "ps7_init.tcl"):
                (exported / name).write_bytes(archive.read(name))
        fsbl_work = kit.new_output(work / "fsbl-build")
        kit.run([env["XILINX_VITIS"] + "/bin/xsct", "-nodisp", HERE / "scripts/fsbl.tcl", xsa],
                cwd=fsbl_work, env=env, log=work / "fsbl-build.log")
        elf = fsbl_work / "fsbl/executable.elf"
        data = elf.read_bytes()
        if data[:6] != b"\x7fELF\x01\x01" or struct.unpack_from("<H", data, 18)[0] != 40:
            raise ValueError("FSBL is not a little-endian ARM32 ELF")
        shutil.copyfile(elf, exported / "fsbl.elf")
        result.update(evidence="VERIFIED_HARDWARE_BUILD", export=str(exported),
                      fsbl_bytes=len(data), static_review="PENDING", timing_report=str(project / "timing_impl.log"))
    except (OSError, ValueError, RuntimeError) as exc:
        result.update(evidence="HARDWARE_BUILD_FAILED", error=str(exc))
        raise
    finally:
        kit.save_json(work / "build-result.json", result)
        kit.save_json(HERE / "work/hardware-build-current.json", result)
    return result


def prepare(work, *, package_clg400=False, tezuka_ps=False, rev5_io_timing=False):
    source = json.loads((HERE / "sources.lock.json").read_text(encoding="utf-8"))["hdl"]
    if source.get("source_mode") == "submodule":
        return prepare_submodule(work, source)
    archive = HERE / "downloads" / ("hdl-" + source["commit"] + ".tar.gz")
    if not archive.exists():
        archive.parent.mkdir(exist_ok=True)
        partial = archive.with_suffix(".part")
        request = urllib.request.Request(source["url"], headers={"User-Agent": "LibreSDR-bootkit"})
        with urllib.request.urlopen(request, timeout=90) as response, partial.open("xb") as output:
            shutil.copyfileobj(response, output)
        partial.rename(archive)
    work = kit.new_output(Path(work).resolve())
    target = work / "hdl"
    kit.extract_source(archive, target)
    kit.save_json(target / ".source.json", source)
    tezuka_ps = tezuka_ps or rev5_io_timing
    package_clg400 = package_clg400 or tezuka_ps
    diff = patch_board(target, package_clg400=package_clg400, tezuka_ps=tezuka_ps,
                       rev5_io_timing=rev5_io_timing)
    diff += patch_tool_compatibility(target)
    if rev5_io_timing:
        diff += patch_tcxo_timing(target)
    (work / "changes.patch").write_text(diff, encoding="utf-8")
    result = dict(evidence="VERIFIED_SOURCE_PREPARATION", source=str(target),
                  source_commit=source["commit"], uart="UART0/MIO14-15",
                  rom_custom_field=REV5_IDENTITY if rev5_io_timing else TEZUKA_IDENTITY if tezuka_ps else IDENTITY + ("; clg400" if package_clg400 else ""),
                  package_source="clg400" if package_clg400 else "fbg676",
                  ps_alignment="TEZUKA_50MHZ_3V3_2V5_ENET_MIO46" if tezuka_ps else "SOURCE_UNCHANGED",
                  rev5_peripherals="USB_MIO47_SD_CD_DISABLED" if rev5_io_timing else "SOURCE_UNCHANGED",
                  tcxo_timing=bool(rev5_io_timing),
                  vio_compatibility="2022.2 revision refresh; all CONFIG values compared before synthesis",
                  package_review="PENDING_EFFECTIVE_VIVADO_CONFIGURATION",
                  hardware_build="PENDING", cold_boot="PENDING")
    kit.save_json(work / "preparation.json", result)
    kit.save_json(HERE / "work/hardware-preparation-current.json", result)
    return result


def prepare_submodule(work, source):
    """Export the reviewed r5 Git tree; its fixes are already in the source."""
    import vendor_sources
    repository = vendor_sources.checked("hdl")

    def git(*args):
        return subprocess.check_output(["git", "-C", repository, *args], text=True, encoding="utf-8").strip()

    commit = source["commit"]
    subprocess.run(["git", "-C", repository, "merge-base", "--is-ancestor",
                    source["base_commit"], commit], check=True)
    board = repository / "projects/libresdr"
    ps7 = (board / "adrv9363z7020_bd.tcl").read_text(encoding="utf-8")
    required = (
        'CONFIG.PCW_UART0_UART0_IO "MIO 14 .. 15"',
        'CONFIG.PCW_PACKAGE_NAME clg400',
        'CONFIG.PCW_CRYSTAL_PERIPHERAL_FREQMHZ 50',
        'CONFIG.PCW_APU_PERIPHERAL_FREQMHZ 650',
        'CONFIG.PCW_PRESET_BANK0_VOLTAGE "LVCMOS 3.3V"',
        'CONFIG.PCW_PRESET_BANK1_VOLTAGE "LVCMOS 2.5V"',
        'CONFIG.PCW_ENET0_RESET_IO "MIO 46"',
        'CONFIG.PCW_USB0_RESET_IO "MIO 47"',
        'CONFIG.PCW_SD0_GRP_CD_ENABLE 0',
    )
    if any(ps7.count(value) != 1 for value in required):
        raise ValueError("HDL pin is not the reviewed r5 PS configuration")
    for name, reference in (("bootkit_tcxo.xdc", "tcxo.xdc"),
                            ("bootkit_vio_compat.tcl", "vio-compat.tcl")):
        if (board / name).read_text(encoding="utf-8") != (HERE / "scripts" / reference).read_text(encoding="utf-8"):
            raise ValueError("HDL pin differs from the reviewed helper: " + name)
    project = (board / "system_project.tcl").read_text(encoding="utf-8")
    if (project.count('"./bootkit_tcxo.xdc"') != 1 or
            project.count('source ./bootkit_vio_compat.tcl') != 1 or
            REV5_IDENTITY not in (board / "system_bd.tcl").read_text(encoding="utf-8") or
            '(* ASYNC_REG = "TRUE" *) reg [3:0] refsmp;' not in
            (board / "include/b205_ref_pll.v").read_text(encoding="utf-8")):
        raise ValueError("HDL pin lacks the reviewed r5 timing/VIO integration")

    work = kit.new_output(Path(work).resolve())
    target = work / "hdl"
    vendor_sources.export("hdl", target)
    kit.save_json(target / ".source.json", source)
    (work / "changes.patch").write_text(git("diff", source["base_commit"], commit,
                                               "--", "projects/libresdr") + "\n", encoding="utf-8")
    result = dict(evidence="VERIFIED_SOURCE_PREPARATION", source=str(target),
                  source_commit=commit, source_base_commit=source["base_commit"],
                  source_mode="PINNED_SUBMODULE_EXPORT", source_repository=str(repository),
                  patches_applied=False, uart="UART0/MIO14-15", rom_custom_field=REV5_IDENTITY,
                  package_source="clg400", ps_alignment="TEZUKA_50MHZ_3V3_2V5_ENET_MIO46",
                  rev5_peripherals="USB_MIO47_SD_CD_DISABLED", tcxo_timing=True,
                  vio_compatibility="2022.2 revision refresh; all CONFIG values compared before synthesis",
                  package_review="PENDING_EFFECTIVE_VIVADO_CONFIGURATION",
                  hardware_build="PENDING", cold_boot="PENDING")
    kit.save_json(work / "preparation.json", result)
    kit.save_json(HERE / "work/hardware-preparation-current.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "probe", "build"])
    parser.add_argument("--work-dir", type=Path, required=True, help="new independent hardware work directory")
    parser.add_argument("--package-clg400", action="store_true", help="apply the separately authorized CLG400 package correction")
    parser.add_argument("--tezuka-ps", action="store_true", help="apply authorized PS 50 MHz, MIO 3.3/2.5 V, Ethernet MIO46 and CLG400; other settings unchanged")
    parser.add_argument("--rev5-io-timing", action="store_true", help="extend Tezuka PS alignment with authorized USB MIO47, SD CD disabled and TCXO/PPS timing; preserves DDR and speed grade")
    parser.add_argument("--toolchain", type=Path, help="copied Xilinx directory containing Vivado/Vitis/Vitis_HLS 2022.2")
    parser.add_argument("--host-deps", type=Path, help="locales and locally extracted libtinfo5 prefix")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 8:
        parser.error("--jobs must be between 1 and 8")
    if args.command == "prepare":
        result = prepare(args.work_dir, package_clg400=args.package_clg400, tezuka_ps=args.tezuka_ps,
                         rev5_io_timing=args.rev5_io_timing)
    else:
        if args.toolchain is None or args.host_deps is None:
            parser.error("probe/build require --toolchain and --host-deps")
        if args.command == "probe":
            result = tool_probe(args.work_dir, args.toolchain, args.host_deps)
        else:
            result = build(args.work_dir, args.toolchain, args.host_deps, args.jobs)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print("BLOCKED: " + str(exc), file=sys.stderr)
        sys.exit(2)
