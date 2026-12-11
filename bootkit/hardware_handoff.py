#!/usr/bin/env python3
"""Bridge the hardware producer and software consumer on the same host or across hosts."""
import argparse
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import hardware
import kit

HERE = Path(__file__).resolve().parent
PAYLOADS = ("system_top.xsa", "system.hwh", "system_top.bit", "ps7_init.c", "ps7_init.h", "ps7_init.tcl", "fsbl.elf")
REPORTS = ("timing-summary.rpt", "clocks.rpt", "clock-interaction.rpt", "cdc.rpt", "exceptions.rpt",
           "critical-paths.rpt", "pps-internal-timing.rpt", "tcxo-objects.tsv", "pps-sync.tsv")
LIMITATIONS = [
    "Experimental candidate; cold boot, ZOCL, network and IIO capture require board validation.",
    "Ethernet MIO46 follows the user-selected Tezuka configuration; schematic MIO9 conflict remains.",
    "Timing uses xc7z020clg400-2; schematic -1 and actual device marking remain unresolved.",
    "External LVDS timing/board skew and ADI handshake CDC require review; digital tuning is enabled.",
]


def read(path):
    return json.loads(Path(path).read_text())


def require_r5(preparation):
    hdl = read(HERE / "sources.lock.json")["hdl"]
    commits = {hdl["commit"]}
    if hdl.get("source_mode") == "submodule":
        # The already-reviewed r5 producer record predates the source commit.
        # Preserve its exact baseline identity rather than relabel old binaries.
        commits.add(hdl["base_commit"])
    expected = dict(evidence="VERIFIED_SOURCE_PREPARATION", uart="UART0/MIO14-15", package_source="clg400",
                    ps_alignment="TEZUKA_50MHZ_3V3_2V5_ENET_MIO46", rev5_peripherals="USB_MIO47_SD_CD_DISABLED",
                    tcxo_timing=True)
    if preparation.get("source_commit") not in commits or any(preparation.get(key) != value for key, value in expected.items()):
        raise ValueError("hardware export requires the pinned --rev5-io-timing preparation")


def verify_export(root):
    """Check actual output lineage and the explicitly selected r5 PS values."""
    with ZipFile(root / "system_top.xsa") as archive:
        for name in PAYLOADS[1:-1]:
            if (root / name).read_bytes() != archive.read(name):
                raise ValueError("hardware export differs from its XSA: " + name)
    if (root / "fsbl-source-ps7_init.c").read_bytes() != (root / "ps7_init.c").read_bytes():
        raise ValueError("FSBL initialization source differs from its XSA")
    parameters = (root / "fsbl-xparameters.h").read_text()
    if "#define STDOUT_BASEADDRESS 0xE0000000" not in parameters:
        raise ValueError("FSBL stdout is not UART0")
    elf = (root / "fsbl.elf").read_bytes()
    if len(elf) < 20 or elf[:6] != b"\x7fELF\x01\x01" or struct.unpack_from("<H", elf, 18)[0] != 40:
        raise ValueError("FSBL is not ARM32 ELF")
    hwh = ET.fromstring((root / "system.hwh").read_bytes())
    ps = hwh.find("./MODULES/MODULE[@INSTANCE='sys_ps7']")
    if ps is None:
        raise ValueError("sys_ps7 is missing from the generated HWH")
    actual = {p.get("NAME"): p.get("VALUE") for p in ps.findall("./PARAMETERS/PARAMETER")}
    expected = {
        "PCW_CRYSTAL_PERIPHERAL_FREQMHZ": "50", "PCW_PRESET_BANK0_VOLTAGE": "LVCMOS 3.3V",
        "PCW_PRESET_BANK1_VOLTAGE": "LVCMOS 2.5V", "PCW_ENET0_RESET_IO": "MIO 46",
        "PCW_USB0_RESET_IO": "MIO 47", "PCW_SD0_GRP_CD_ENABLE": "0", "PCW_PACKAGE_NAME": "clg400",
        "PCW_UART0_UART0_IO": "MIO 14 .. 15", "PCW_DDR_RAM_HIGHADDR": "0x3FFFFFFF",
        "PCW_USE_S_AXI_HP1": "1", "PCW_USE_S_AXI_HP2": "1",
        "PCW_S_AXI_HP1_FREQMHZ": "100", "PCW_S_AXI_HP2_FREQMHZ": "100", "PCW_NUM_F2P_INTR_INPUTS": "16",
    }
    for key, value in expected.items():
        if actual.get(key) != value:
            raise ValueError(f"generated r5 PS parameter differs: {key}={actual.get(key)}; expected {value}")
    for key, value in (("PCW_ACT_APU_PERIPHERAL_FREQMHZ", 650), ("PCW_UIPARAM_ACT_DDR_FREQ_MHZ", 525)):
        if float(actual.get(key, "nan")) != value:
            raise ValueError("generated r5 frequency differs: " + key)
        expected[key] = actual[key]
    timing = hardware.timing_report((root / "timing-audit/timing-summary.rpt").read_text())
    if not timing["internal_timing_pass"]:
        raise ValueError("hardware export lacks passing internal timing coverage/slack")
    clocks = (root / "timing-audit/tcxo-objects.tsv").read_text().splitlines()[1:]
    if [row.split("\t")[2:] for row in clocks] != [["25.000", "tcxo_clk"], ["10.000", "tcxo_clk"], ["5.000", "tcxo_clk"]]:
        raise ValueError("TCXO generated-clock relationships differ")
    sync = (root / "timing-audit/pps-sync.tsv").read_text().splitlines()[1:]
    if len(sync) != 4 or not all(row.endswith("\t1") for row in sync):
        raise ValueError("PPS synchronizer ASYNC_REG properties differ")
    return dict(evidence="VERIFIED_EXPORTED_R5_CONFIGURATION", parameters=expected, timing=timing,
                xsa_payload_match=True, fsbl_initialization_match=True, board_validation="PENDING")


def export(work, output):
    work = Path(work).resolve()
    build, prep = read(work / "build-result.json"), read(work / "preparation.json")
    if build.get("evidence") != "VERIFIED_HARDWARE_BUILD" or build.get("preparation") != prep:
        raise ValueError("hardware build/preparation lacks a matching successful record")
    require_r5(prep)
    files = {name: work / "export" / name for name in PAYLOADS}
    files.update({name: work / name for name in ("preparation.json", "build-result.json", "changes.patch", "fsbl-build.log")})
    files.update({"timing-audit/" + name: work / "timing-audit" / name for name in REPORTS})
    files.update({"fsbl-source-ps7_init.c": work / "fsbl-build/fsbl/ps7_init.c",
                  "fsbl-xparameters.h": work / "fsbl-build/fsbl/zynq_fsbl_bsp/ps7_cortexa9_0/include/xparameters.h"})
    for source in files.values():
        if not source.is_file() or source.stat().st_size == 0:
            raise ValueError("hardware export input missing: " + str(source))
    output = kit.new_output(Path(output).resolve())
    for name, source in files.items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    review = verify_export(output)
    kit.save_json(output / "static-export-check.json", review)
    result = dict(evidence="VERIFIED_PORTABLE_HARDWARE_EXPORT", source_build=str(work),
                  source_commit=prep["source_commit"], files=sorted(files), review="PENDING", cold_boot="PENDING")
    kit.save_json(output / "export.json", result)
    return result


def candidate(exported, build, output):
    exported, build = Path(exported).resolve(), Path(build).resolve()
    export_record = read(exported / "export.json")
    if export_record.get("evidence") != "VERIFIED_PORTABLE_HARDWARE_EXPORT":
        raise ValueError("select a successful portable hardware export")
    prep = read(exported / "preparation.json")
    require_r5(prep)
    review = verify_export(exported)
    linux, dtc = build / "build/linux-custom", build / "host/bin/dtc"
    if not linux.is_dir() or not dtc.is_file():
        raise ValueError("candidate DTB requires this software host's native kernel and DTC")
    output = kit.new_output(Path(output).resolve())
    # Evidence is portable. Historical native paths in records are provenance,
    # never opened on the consumer host.
    shutil.copytree(exported, output / "hardware-evidence")
    for name in PAYLOADS:
        shutil.copyfile(exported / name, output / name)
    for target in ("linux", "uboot"):
        (output / target).mkdir()
        shutil.copyfile(HERE / "boards/libresdr" / target / "libresdr.dts", output / target / "libresdr.dts")
    log = output / "dtc.log"
    with (output / "libresdr.pp.dts").open("xb") as preprocessed, log.open("wb") as errors:
        subprocess.run(["gcc", "-E", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                        "-I", linux / "arch/arm/boot/dts", "-I", linux / "scripts/dtc/include-prefixes",
                        output / "linux/libresdr.dts"], stdout=preprocessed, stderr=errors, check=True)
    kit.run([dtc, "-I", "dts", "-O", "dtb", "-o", output / "libresdr.dtb", output / "libresdr.pp.dts"], log=log)
    manifest = dict(id=output.name, target="libresdr", lineage="sdy623/hdl@" + prep["source_commit"] +
                    "; --rev5-io-timing; Vivado/Vitis 2022.2; same-XSA FSBL",
                    files=dict(xsa="system_top.xsa", hwh="system.hwh", bit="system_top.bit", fsbl="fsbl.elf",
                               dtb="libresdr.dtb", linux_dts="linux/libresdr.dts", uboot_dts="uboot/libresdr.dts"),
                    approval=dict(status="PENDING", record="", scope="REVIEW_REQUIRED"),
                    limitations=LIMITATIONS, card_write="NOT_AUTHORIZED", cold_boot="PENDING")
    audit = kit.audit_hardware(dict(id=manifest["id"], lineage=manifest["lineage"],
                                   files={key: manifest["files"][key] for key in ("xsa", "hwh", "bit", "dtb")}), output)
    kit.save_json(output / "static-audit.json", audit)
    if audit["findings"]:
        raise ValueError("candidate hardware/DT contract failed; inspect static-audit.json")
    review["board_dtb"] = kit.board_dtb_contract(output / "libresdr.dtb", output / "system.hwh")
    kit.save_json(output / "static-contract.json", review)
    (output / "REVIEW_REQUIRED.md").write_text(
        "# New hardware handoff: review required\n\n"
        "Inspect static-contract.json, static-audit.json and hardware-evidence/changes.patch.\n"
        "Review all DDR/PLL/MIO parameters and report_cdc/external I/O coverage against the approved r5 evidence.\n"
        "Record the separately authorized scope and rollback using a verified full-card backup.\n"
        "Only after review, add a nonempty review record in this bundle and set manifest approval status/record.\n"
        "Do not copy the previous bundle's approval to a new build.\n\n" +
        "\n".join("- " + item for item in LIMITATIONS) + "\n", encoding="utf-8")
    kit.save_json(output / "manifest.json", manifest)
    return dict(evidence="VERIFIED_CANDIDATE_STATIC_CONTRACT", output=str(output), approval="PENDING", cold_boot="PENDING")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("export", "candidate"))
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--build-dir", type=Path)
    args = parser.parse_args()
    if args.command == "candidate" and args.build_dir is None:
        parser.error("candidate requires --build-dir on the software host")
    result = export(args.source, args.output) if args.command == "export" else candidate(args.source, args.build_dir, args.output)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print("BLOCKED: " + str(exc), file=sys.stderr)
        sys.exit(2)
