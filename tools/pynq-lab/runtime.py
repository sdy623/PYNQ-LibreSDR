"""Read-only Linux IIO/DMAC snapshot and offline HWH ownership comparison.

collect only reads selected sysfs/DT properties and kernel release. It never
opens an IIO character device, MMIO, debugfs, a DMA buffer or FPGA manager.
check compares the snapshot with a selected HWH; it does not authorize loading.
"""
import argparse
import datetime
import json
import os
import sys
from pathlib import Path

from audit import cells, hardware, parent, reg_ranges, string

PROPERTIES = {"model","compatible","reg","ranges","status","phandle","linux,phandle",
              "#address-cells","#size-cells","#dma-cells","dmas","dma-names"}
ATTRIBUTES = ("name","in_voltage_sampling_frequency","in_voltage_rf_bandwidth",
              "in_voltage0_hardwaregain","in_voltage1_hardwaregain",
              "in_voltage0_gain_control_mode","in_voltage1_gain_control_mode",
              "out_altvoltage0_RX_LO_frequency")


def collect(root):
    root=Path(root).resolve()
    dt=root/"sys/firmware/devicetree/base"
    errors=[]
    def error(path, exc):
        errors.append(dict(path=str(path),error=str(exc)))
    def inside(path):
        resolved=path.resolve()
        resolved.relative_to(root)
        return resolved
    def read(path, required=False, binary=False):
        try:
            inside(path)
            with path.open("rb") as f:
                value=f.read(65537)
            if len(value)>65536: raise ValueError("property exceeds 64 KiB")
            return value if binary else value.decode("utf-8").strip()
        except FileNotFoundError as e:
            if required: error(path,e)
        except (OSError,ValueError,UnicodeError) as e: error(path,e)
        return None
    def entries(path, required=False):
        try:
            inside(path)
            return sorted(path.iterdir(),key=lambda p:p.name)
        except FileNotFoundError as e:
            if required: error(path,e)
        except (OSError,ValueError) as e: error(path,e)
        return []
    def identity(dev):
        # IIO devices inherit the platform parent's of_node and driver in
        # kernels which do not put these links directly on iio:deviceN.
        found=dict(of_node=None,driver=None)
        try:
            actual=inside(dev)
            candidates=[actual]
            if dev.name.startswith("iio:device"):
                if (actual/"device").exists(): candidates.append(inside(actual/"device"))
                if actual.parent!=root: candidates.append(actual.parent)
            for p in candidates:
                for field in found:
                    if found[field] is not None or not (p/field).is_symlink(): continue
                    target=inside(p/field)
                    if not target.exists(): raise ValueError("broken "+field+" symlink")
                    found[field]="/"+target.relative_to(dt).as_posix() if field=="of_node" else target.name
                if all(found.values()): break
        except (OSError,ValueError) as e: error(dev,e)
        return found
    nodes={}
    if not dt.is_dir(): error(dt,"live device tree is missing")
    else:
        def visit(path):
            props={}
            for child in entries(path,required=True):
                if child.is_dir() and not child.is_symlink(): visit(child)
                elif child.name in PROPERTIES:
                    value=read(child,required=True,binary=True)
                    if value is not None: props[child.name]=value.hex()
            rel=path.relative_to(dt).as_posix()
            nodes["/" if rel=="." else "/"+rel]=props
        visit(dt)
    platforms=[]
    for dev in entries(root/"sys/bus/platform/devices",required=True):
        row=dict(id=dev.name,**identity(dev))
        if row["of_node"]: platforms.append(row)
    iios=[]
    for dev in entries(root/"sys/bus/iio/devices",required=True):
        if not dev.name.startswith("iio:device"): continue
        row=dict(id=dev.name,**identity(dev),
                 attrs={key:read(dev/key) for key in ATTRIBUTES if (dev/key).exists()},
                 buffer={key:read(dev/"buffer"/key) for key in ("enable","length")},scan={})
        for p in entries(dev/"scan_elements"):
            if p.name.endswith(("_type","_index","_en")): row["scan"][p.name]=read(p,required=True)
        iios.append(row)
    # No state is changed to make a snapshot look idle. Detect a driver/buffer
    # change while collecting and require a fresh snapshot rather than mixing it.
    for rows,folder in ((platforms,"platform"),(iios,"iio")):
        for row in rows:
            dev=root/"sys/bus"/folder/"devices"/row["id"]
            if identity(dev)!=dict(of_node=row["of_node"],driver=row["driver"]):
                error(dev,"binding changed during snapshot")
            if folder=="iio" and read(dev/"buffer/enable")!=row["buffer"]["enable"]:
                error(dev,"buffer state changed during snapshot")
    return dict(schema=1,source="LIVE_SYSFS" if os.name=="posix" and root==Path("/") else "FIXTURE_SYSFS",
                collected_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                kernel_release=read(root/"proc/sys/kernel/osrelease",required=True),
                nodes=nodes,platform=platforms,iio=iios,errors=errors)


def _number(props, name, default):
    values=cells(props[name]) if name in props else (default,)
    if len(values)!=1: raise ValueError("invalid "+name)
    return values[0]


def physical_ranges(nodes,path):
    """Translate reg through each simple-bus ranges; absent ranges is unknown."""
    result=reg_ranges(nodes,path)
    bus=parent(path)
    def join(values):
        n=0
        for v in values: n=(n<<32)|v
        return n
    while bus!="/":
        p=nodes[bus]
        if "ranges" not in p: raise ValueError("missing address translation at "+bus)
        if p["ranges"]:
            ac=_number(p,"#address-cells",2)
            pc=_number(nodes[parent(bus)],"#address-cells",2)
            sc=_number(p,"#size-cells",1)
            width=ac+pc+sc
            data=cells(p["ranges"])
            if not width or len(data)%width: raise ValueError("invalid ranges at "+bus)
            ranges=[(join(data[i:i+ac]),join(data[i+ac:i+ac+pc]),join(data[i+ac+pc:i+width]))
                    for i in range(0,len(data),width)]
            translated=[]
            for address,size in result:
                hits=[(cpu+address-child,size) for child,cpu,length in ranges
                      if child<=address and address+size<=child+length]
                if len(hits)!=1: raise ValueError("ambiguous or unmapped address at "+bus)
                translated.extend(hits)
            result=translated
        bus=parent(bus)
    return result


def enabled(nodes,path):
    while True:
        if string(nodes[path].get("status",b"okay\0")) not in ("","ok","okay"): return False
        if path=="/": return True
        path=parent(path)


def check(snapshot,hw):
    if snapshot.get("schema")!=1: raise ValueError("unsupported runtime snapshot schema")
    findings=[]
    def add(code,detail): findings.append(dict(code=code,detail=detail))
    if snapshot["errors"]: add("SNAPSHOT_INCOMPLETE",snapshot["errors"])
    nodes={k:{p:bytes.fromhex(v) for p,v in props.items()} for k,props in snapshot["nodes"].items()}
    if "/" not in nodes: add("DT_MISSING","No live device tree root")
    phandles={}
    for path,props in nodes.items():
        key=props.get("phandle",props.get("linux,phandle"))
        if key is not None:
            values=cells(key)
            if len(values)!=1 or values[0] in phandles: raise ValueError("invalid or duplicate phandle")
            phandles[values[0]]=path
    routes=[]
    for path,props in nodes.items():
        if "dmas" not in props: continue
        try:
            values=cells(props["dmas"]);names=props.get("dma-names",b"").rstrip(b"\0").split(b"\0")
            i=0;index=0
            while i<len(values):
                provider=phandles[values[i]]
                count=_number(nodes[provider],"#dma-cells",-1)
                if count<0 or i+count>=len(values) or index>=len(names):
                    raise ValueError("incomplete DMA specifier")
                routes.append(dict(consumer=path,provider=provider,name=string(names[index]),
                                   args=list(values[i+1:i+count+1])))
                i+=count+1;index+=1
            if index!=len(names): raise ValueError("DMA names/specifiers differ in length")
        except (KeyError,ValueError) as e: add("DMA_SPECIFIER_INVALID",dict(path=path,error=str(e)))
    live_dma=[]
    for path,props in nodes.items():
        if b"adi,axi-dmac-1.00.a" not in props.get("compatible",b"").split(b"\0"): continue
        try: live_dma.append(dict(path=path,ranges=physical_ranges(nodes,path)))
        except (KeyError,ValueError) as e: add("DMA_ADDRESS_UNKNOWN",dict(path=path,error=str(e)))
    dma=[]
    for expected in hw["registers"]:
        if expected["dma_kind"]!="ADI AXI DMAC": continue
        direction="rx" if expected["dma_dest"]=="0" else "tx" if expected["dma_src"]=="0" else "unknown"
        row=dict(name=expected["name"],base=expected["base"],size=expected["size"],direction=direction,iio=[])
        dma.append(row)
        hits=[d for d in live_dma if d["ranges"] and d["ranges"][0][0]==expected["base"]]
        if len(hits)!=1:
            add("DMA_DT_MISSING",dict(name=row["name"],matches=len(hits)));continue
        node=hits[0]["path"];row["of_node"]=node
        if hits[0]["ranges"]!=[(expected["base"],expected["size"])]: add("DMA_RANGE_MISMATCH",row["name"])
        if not enabled(nodes,node): add("DMA_DT_DISABLED",node)
        bound=[d for d in snapshot["platform"] if d["of_node"]==node]
        if len(bound)!=1: add("DMA_PLATFORM_MISSING",dict(path=node,matches=len(bound)))
        else:
            row["driver"]=bound[0]["driver"]
            if not row["driver"]: add("DMA_DRIVER_UNBOUND",node)
            elif row["driver"]!="dma-axi-dmac": add("DMA_DRIVER_MISMATCH",dict(path=node,driver=row["driver"]))
        candidates=[r for r in routes if r["provider"]==node and r["name"]==direction]
        for route in candidates:
            if route["args"]!=[0]: add("DMA_CHANNEL_MISMATCH",route)
            for iio in snapshot["iio"]:
                if iio["of_node"]!=route["consumer"]: continue
                row["iio"].append(dict(iio,route=route))
                if not enabled(nodes,route["consumer"]): add("IIO_DT_DISABLED",route["consumer"])
                if not iio["driver"]: add("IIO_DRIVER_UNBOUND",iio["id"])
                state=iio["buffer"].get("enable")
                if state=="1": add("IIO_BUFFER_BUSY",iio["id"])
                elif state!="0": add("IIO_BUFFER_STATE_UNKNOWN",iio["id"])
                if not any(k.endswith("_type") and v for k,v in iio["scan"].items()):
                    add("IIO_SCAN_FORMAT_MISSING",iio["id"])
        if len(row["iio"])!=1: add("IIO_ROUTE_MISSING",dict(name=row["name"],matches=len(row["iio"])))
    if not dma: add("HWH_DMA_MISSING","No ADI AXI DMAC contract in selected HWH")
    return dict(schema=1,evidence_source=snapshot["source"],kernel_release=snapshot.get("kernel_release"),
                dma=dma,findings=findings,capture="PENDING",design_identity="PENDING",
                gate="BLOCKED_RUNTIME" if findings else "BINDINGS_CONSISTENT_CAPTURE_PENDING")


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest="command",required=True)
    cap=sub.add_parser("collect",help="read selected Linux sysfs attributes only")
    cap.add_argument("--root",type=Path,required=True,help="/ for live Linux; an exported fixture root otherwise")
    cap.add_argument("--out",type=Path,required=True)
    compare=sub.add_parser("check",help="offline snapshot versus the intended HWH")
    compare.add_argument("snapshot",type=Path)
    compare.add_argument("--hwh",type=Path,required=True)
    compare.add_argument("--out",type=Path,required=True)
    args=ap.parse_args()
    try:
        if args.command=="collect":
            result=collect(args.root)
            rc=2 if result["errors"] else 0
        else:
            result=check(json.loads(args.snapshot.read_text("utf-8")),hardware(args.hwh.read_bytes()))
            rc=2 if result["findings"] else 0
        args.out.parent.mkdir(parents=True,exist_ok=True)
        args.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
        print(result.get("gate",result["source"] if "source" in result else ""),args.out)
        return rc
    except (OSError,ValueError,KeyError) as e:
        print(str(e),file=sys.stderr);return 1


if __name__=="__main__": sys.exit(main())
