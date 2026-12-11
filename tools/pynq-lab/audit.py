"""Read-only XSA/HWH/bit/DTB consistency gate for a static LibreSDR PYNQ lab.

Only the Python standard library is required. No PYNQ import, device access,
mount, firmware build or FPGA loading is performed.
"""
import argparse
import json
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "evidence/20260901-115756/boot-analysis"
SOURCE = EVIDENCE / "source-tree/home/xlinx"


def string(value):
    return value.rstrip(b"\0").decode("utf-8")


def cells(value):
    if len(value) % 4:
        raise ValueError("DT cell value is not aligned")
    return struct.unpack(f">{len(value)//4}I", value)


def read_fdt(data):
    """Read FDT v17 structure/properties, preserving bytes rather than guessing types."""
    if len(data) < 40:
        raise ValueError("short FDT header")
    magic, size, off, so, _, version, last, _, slen, length = struct.unpack(">10I", data[:40])
    if magic != 0xD00DFEED or version < 17 or last > 17:
        raise ValueError("unsupported FDT header")
    if size > len(data) or off + length > size or so + slen > size:
        raise ValueError("FDT section outside declared size")
    names = data[so:so+slen]
    end = off+length
    stack, nodes = [], {}
    while off+4 <= end:
        token = struct.unpack_from(">I", data, off)[0]
        off += 4
        if token == 1:
            nul = data.find(b"\0", off, end)
            if nul < 0:
                raise ValueError("unterminated node")
            name = data[off:nul].decode("ascii")
            path = (stack[-1].rstrip("/") + "/" + name) if stack else "/"
            if path in nodes:
                raise ValueError("duplicate FDT node")
            nodes[path] = {}
            stack.append(path)
            off = (nul+4)&~3
        elif token == 2:
            if not stack:
                raise ValueError("unbalanced FDT node")
            stack.pop()
        elif token == 3:
            if not stack or off+8 > end:
                raise ValueError("property outside FDT node")
            n, ni = struct.unpack_from(">2I", data, off)
            off += 8
            nul = names.find(b"\0", ni)
            if ni >= len(names) or nul < 0 or off+n > end:
                raise ValueError("invalid FDT property bounds")
            name = names[ni:nul].decode("ascii")
            if name in nodes[stack[-1]]:
                raise ValueError("duplicate FDT property")
            nodes[stack[-1]][name] = data[off:off+n]
            off = (off+n+3)&~3
        elif token == 4:
            pass
        elif token == 9:
            if stack:
                raise ValueError("FDT ended inside node")
            return nodes
        else:
            raise ValueError(f"unknown FDT token {token}")
    raise ValueError("missing FDT END")


def parent(path):
    return path.rsplit("/", 1)[0] or "/"


def reg_ranges(nodes, path):
    # Address/size cells belong to this node's parent, not its own children.
    owner = nodes[parent(path)]
    ac = cells(owner.get("#address-cells", struct.pack(">I", 2)))[0]
    sc = cells(owner.get("#size-cells", struct.pack(">I", 1)))[0]
    v = cells(nodes[path].get("reg", b""))
    width = ac+sc
    if not width or len(v) % width:
        raise ValueError(f"bad reg cells at {path}")
    def join(seq):
        value = 0
        for cell in seq:
            value = value*2**32 + cell
        return value
    return [(join(v[i:i+ac]), join(v[i+ac:i+width])) for i in range(0, len(v), width)]


def device_tree(data):
    nodes = read_fdt(data)
    fit = None
    if "/configurations" in nodes:
        config = string(nodes["/configurations"]["default"])
        fdt_name = string(nodes["/configurations/"+config]["fdt"])
        image = nodes["/images/"+fdt_name]
        if image.get("compression",b"none\0") != b"none\0":
            raise ValueError("compressed FIT FDT not supported")
        fit = dict(config=config,image=fdt_name)
        nodes = read_fdt(image["data"])
    aliases = {k:string(v) for k,v in nodes.get("/aliases", {}).items()}
    chosen = nodes.get("/chosen", {})
    stdout = string(chosen.get("stdout-path", b""))
    path = stdout.split(":")[0]
    path = aliases.get(path, path)
    dmac, memory, serial = [], [], []
    for name, props in nodes.items():
        compat = props.get("compatible", b"").split(b"\0")
        if props.get("device_type") == b"memory\0":
            memory.extend(reg_ranges(nodes,name))
        if b"adi,axi-dmac-1.00.a" in compat:
            dmac.append(dict(path=name, ranges=reg_ranges(nodes,name),
                             status=string(props.get("status",b"okay\0"))))
        if b"xlnx,xuartps" in compat:
            serial.append(dict(path=name,ranges=reg_ranges(nodes,name),
                               status=string(props.get("status",b"okay\0"))))
    uart_base = reg_ranges(nodes,path)[0][0] if path in nodes and "reg" in nodes[path] else None
    # Empty/missing status means available by the DT convention.
    uart_status = string(nodes.get(path,{}).get("status",b"okay\0")) if path in nodes else None
    return dict(model=string(nodes["/"].get("model",b"")), aliases=aliases,fit=fit,serial=serial,
                stdout=stdout, resolved_stdout=path, stdout_exists=path in nodes,
                stdout_status=uart_status, uart_base=uart_base, memory=memory,
                memory_bytes=sum(s for _,s in memory), dmac=dmac,
                bootargs=string(chosen.get("bootargs",b"")))


def hardware(data):
    root = ET.fromstring(data)
    modules = {m.get("INSTANCE"):m for m in root.findall("./MODULES/MODULE")}
    ps = modules["sys_ps7"]
    parameters = {p.get("NAME"):p.get("VALUE") for p in ps.findall("./PARAMETERS/PARAMETER")}
    registers = []
    for r in ps.findall("./MEMORYMAP/MEMRANGE"):
        if r.get("MEMTYPE") != "REGISTER":
            continue
        module = modules[r.get("INSTANCE")]
        p = {p.get("NAME"):p.get("VALUE") for p in module.findall("./PARAMETERS/PARAMETER")}
        base, high = int(r.get("BASEVALUE"),0), int(r.get("HIGHVALUE"),0)
        if base > high:
            raise ValueError("reversed HWH range")
        is_adi = module.get("MODTYPE") == "axi_dmac"
        registers.append(dict(name=r.get("INSTANCE"), vlnv=module.get("VLNV"),
            base=base, size=high-base+1,
            intended_owner="linux-iio/adi-dmac" if is_adi else "PENDING: inspect Linux driver ownership",
            dma_kind="ADI AXI DMAC" if is_adi else None,
            dma_src=p.get("DMA_TYPE_SRC"), dma_dest=p.get("DMA_TYPE_DEST"),
            memory_ports=[x.attrib for x in module.findall("./MEMORYMAP/MEMRANGE")]))
    uart = []
    for i in range(2):
        base = int(parameters[f"PCW_UART{i}_BASEADDR"],0)
        enabled = parameters[f"PCW_UART{i}_PERIPHERAL_ENABLE"] == "1"
        ports = [p.attrib for p in ps.findall("./PORTS/PORT") if p.get("NAME","").startswith(f"UART{i}_")]
        uart.append(dict(index=i,base=base,enabled=enabled,
                         route=parameters[f"PCW_UART{i}_UART{i}_IO"],ports=ports))
    external = [dict(p.attrib, connections=[c.attrib for c in p.findall("./CONNECTIONS/CONNECTION")])
                for p in root.findall("./EXTERNALPORTS/PORT")
                if any(c.get("INSTANCE")=="sys_ps7" and c.get("PORT","").startswith("UART")
                       for c in p.findall("./CONNECTIONS/CONNECTION"))]
    return dict(vivado=root.get("VIVADOVERSION"), part=root.find("SYSTEMINFO").attrib,
                memory_bytes=int(parameters["PCW_DDR_RAM_HIGHADDR"],0)+1,
                uart=uart, uart_external_ports=external, registers=registers)


def report(bundle, root=ROOT):
    files = {k:root / v for k,v in bundle["files"].items()}
    with ZipFile(files["xsa"]) as archive:
        meta = json.loads(archive.read("xsa.json"))
        hwh = archive.read("system.hwh")
        embedded_bit = archive.read("system_top.bit")
    hw, dt = hardware(hwh), device_tree(files["dtb"].read_bytes())
    findings=[]
    def finding(code, detail):
        findings.append(dict(evidence="VERIFIED",code=code,detail=detail))
    pairs={}
    for key,inside in (("hwh",hwh),("bit",embedded_bit)):
        if key in files:
            pairs[key] = files[key].read_bytes() == inside
            if not pairs[key]:
                finding(f"{key.upper()}_XSA_MISMATCH", f"Loose {key} differs byte-for-byte from XSA entry")
    if hw["memory_bytes"] != dt["memory_bytes"]:
        finding("DDR_DESCRIPTION_MISMATCH",f'XSA {hw["memory_bytes"]} bytes; DT {dt["memory_bytes"]} bytes. A smaller DT may be deliberate; confirmation is required.')
    if not dt["stdout_exists"]:
        finding("STDOUT_PATH_MISSING",f'DT stdout-path {dt["stdout"]!r} does not resolve to a node')
    elif dt["stdout_status"] not in ("okay","ok",""):
        finding("STDOUT_DISABLED",f'DT console node status={dt["stdout_status"]}')
    for serial in dt["serial"]:
        if serial["status"] not in ("okay","ok",""):
            continue
        wanted=next((u for u in hw["uart"] if u["base"]==serial["ranges"][0][0]),None)
        if wanted is not None and not wanted["enabled"]:
            finding("UART_STAGE_MISMATCH",f'DT enables UART{wanted["index"]}, disabled in XSA')
    for u in hw["uart"]:
        exported=any(c["PORT"].startswith(f'UART{u["index"]}_')
                     for p in hw["uart_external_ports"] for c in p["connections"])
        if u["enabled"] and u["route"]=="EMIO" and not exported:
            finding("UART_EMIO_NOT_EXPORTED",f'UART{u["index"]} configured EMIO; no UART external port in HWH')
    dmac = [r for r in hw["registers"] if r["dma_kind"]]
    for r in dmac:
        match = [d for d in dt["dmac"] if d["ranges"] and d["ranges"][0][0]==r["base"]]
        if len(match)!=1:
            finding("DMA_DT_MISSING",f'{r["name"]} at {r["base"]:#x}: {len(match)} matching DT nodes')
        elif match[0]["ranges"][0][1] != r["size"]:
            finding("DMA_RANGE_MISMATCH",f'{r["name"]}: HWH size {r["size"]:#x}, DT {match[0]["ranges"][0][1]:#x}')
        elif match[0]["status"] not in ("okay","ok",""):
            finding("DMA_DT_DISABLED",f'{r["name"]}: DT node is {match[0]["status"]}')
    return dict(schema=1,id=bundle["id"], evidence="VERIFIED_STATIC",
                deployment="PENDING", lineage=bundle["lineage"],
                files={k:str(p.relative_to(root)) for k,p in files.items()},
                sizes={k:p.stat().st_size for k,p in files.items()},
                archive_mtime_ns={k:p.stat().st_mtime_ns for k,p in files.items()},
                xsa={"tool":meta["generatedVersion"],"part":meta["devices"][0]["part"]["name"],
                     "timestamp":meta["generatedTimestamp"],"platform_state":meta.get("platformState")},
                pair_bytes_equal=pairs,hardware=hw,device_tree=dt,findings=findings,
                gate="BLOCKED_STATIC_MISMATCH" if findings else "STATIC_CONSISTENT_HARDWARE_PENDING")


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest",type=Path,default=Path(__file__).with_name("bundles.json"))
    ap.add_argument("--out",type=Path,default=ROOT/"analysis/pynq-lab/audit.json")
    ap.add_argument("--strict",action="store_true",help="exit 2 when any static finding remains")
    args=ap.parse_args()
    bundles=json.loads(args.manifest.read_text("utf-8"))
    results=[report(b) for b in bundles]
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(results,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    for r in results:
        print(r["id"],r["gate"],",".join(f["code"] for f in r["findings"]))
    return 2 if args.strict and any(r["findings"] for r in results) else 0


if __name__=="__main__":
    sys.exit(main())

