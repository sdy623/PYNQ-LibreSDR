"""Check LibreSDR DT DMA/clock/GPIO contracts beyond the shared boot audit."""
import argparse
import importlib.util
import json
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("static_audit", ROOT / "tools/pynq-lab/audit.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def check_linux(dtb, hwh, *, rf_profile="ad9363a"):
    if rf_profile not in ("ad9363a", "ad9361"):
        raise ValueError("unsupported RF profile")
    nodes = audit.read_fdt(dtb)
    xml = ET.fromstring(hwh)
    modules = {m.get("INSTANCE"): m for m in xml.findall("./MODULES/MODULE")}
    handles = {audit.cells(p["phandle"])[0]: path for path, p in nodes.items() if "phandle" in p}

    def require(condition, message):
        if not condition:
            raise ValueError(message)

    def at(base):
        paths = [path for path, props in nodes.items() if "reg" in props
                 and audit.reg_ranges(nodes, path) and audit.reg_ranges(nodes, path)[0][0] == base]
        require(len(paths) == 1, f"expected one node at {base:#x}")
        return paths[0], nodes[paths[0]]

    def cells(props, name):
        return audit.cells(props.get(name, b""))

    results = {}
    for instance, base in [("axi_ad9361_adc_dma", 0x7c400000), ("axi_ad9361_dac_dma", 0x7c420000)]:
        module = modules[instance]
        params = {p.get("NAME"): p.get("VALUE") for p in module.findall("./PARAMETERS/PARAMETER")}
        ports = {p.get("NAME"): p for p in module.findall("./PORTS/PORT")}
        connections = ports["irq"].findall("./CONNECTIONS/CONNECTION")
        require(len(connections) == 1 and connections[0].get("INSTANCE") == "sys_concat_intc", "unexpected IRQ topology")
        pin = int(connections[0].get("PORT").removeprefix("In"))
        require(0 <= pin < 16, "invalid IRQ_F2P index")
        spi = (61 + pin if pin < 8 else 84 + pin - 8) - 32
        path, props = at(base)
        require(cells(props, "interrupts") == (0, spi, 4), f"{instance}: GIC SPI mapping mismatch")
        clkcon = ports["s_axi_aclk"].findall("./CONNECTIONS/CONNECTION")
        require(len(clkcon) == 1 and clkcon[0].get("INSTANCE") == "sys_ps7", "unexpected DMA clock source")
        clock_index = 15 + int(clkcon[0].get("PORT").removeprefix("FCLK_CLK"))
        clock = cells(props, "clocks")
        require(len(clock) == 2 and clock[1] == clock_index, f"{instance}: FCLK index mismatch")
        require(b"xlnx,ps7-clkc" in nodes[handles[clock[0]]]["compatible"], "DMA clock is not PS clkc")
        channel = nodes[path + "/adi,channels/dma-channel@0"]
        for prop, parameter in [("source-bus-width", "DMA_DATA_WIDTH_SRC"), ("destination-bus-width", "DMA_DATA_WIDTH_DEST"), ("source-bus-type", "DMA_TYPE_SRC"), ("destination-bus-type", "DMA_TYPE_DEST")]:
            require(cells(channel, "adi," + prop) == (int(params[parameter]),), f"{instance}: {prop} mismatch")
        results[instance] = dict(irq_f2p=pin, gic_id=spi+32, dt_spi=spi, clkc_index=clock_index)

    rxpath, _ = at(0x7c400000)
    txpath, _ = at(0x7c420000)
    _, adc = at(0x79020000)
    _, dac = at(0x79024000)
    for props, owner in [(adc, rxpath), (dac, txpath)]:
        dma = cells(props, "dmas")
        require(len(dma) == 2 and dma[1] == 0 and handles[dma[0]] == owner, "ADC/DDS DMA owner mismatch")
    phy_path = handles[cells(adc, "spibus-connected")[0]]
    phy = nodes[phy_path]
    require(phy["compatible"] == ("adi," + rf_profile).encode() + b"\0", "RF driver binding differs from explicit profile " + rf_profile)
    require("adi,2rx-2tx-mode-enable" not in phy, "initial one-channel mode changed")
    for name, gpio in [("en_agc",98), ("sync",99), ("reset",100), ("enable",101), ("txnrx",102)]:
        value = cells(phy, name + "-gpios")
        require(len(value) == 3 and value[1:] == (gpio, 0), f"RF GPIO mismatch: {name}")
        require(handles[value[0]] == at(0xe000a000)[0], "RF GPIO controller mismatch")
    ref = cells(phy, "clocks")
    require(len(ref) == 1 and cells(nodes[handles[ref[0]]], "clock-frequency") == (40000000,), "RF reference clock mismatch")
    require(cells(nodes["/axi/slcr@f8000000/clkc@100"], "ps-clk-frequency") == (50000000,), "PS reference clock mismatch")
    _, usb = at(0xe0002000)
    require(cells(usb, "xlnx,phy-reset-gpio")[1:] == (47, 0), "USB reset GPIO mismatch")
    require("usb-phy" not in usb, "ULPI creation/reset path bypassed by external PHY")
    _, sd = at(0xe0100000)
    require("broken-cd" in sd and "disable-wp" in sd and cells(sd, "bus-width") == (4,), "SD wiring mismatch")
    require(nodes["/zocl"]["compatible"] == b"xlnx,zocl\0" and not any(k in nodes["/zocl"] for k in ("reg", "interrupts")), "ZOCL must not claim invented PL resources")
    require(at(0xe000d000)[1]["status"] == b"disabled\0", "QSPI must remain disabled")
    require(audit.device_tree(dtb)["memory_bytes"] == 0x40000000, "memory is not 1 GiB")
    require(audit.device_tree(dtb)["uart_base"] == 0xe0000000, "console must be UART0")
    return dict(evidence="VERIFIED_DTB_HWH_MAPPING", rf_profile=rf_profile, dma=results, rf_gpios=[98,99,100,101,102], rf_reference_hz=40000000, ps_reference_hz=50000000, usb_reset_mio=47, hardware_runtime="PENDING")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dtb", type=Path, required=True)
    ap.add_argument("--hwh", type=Path, required=True)
    ap.add_argument("--output", type=Path)
    ap.add_argument("--rf-profile", choices=("ad9363a", "ad9361"), default="ad9363a")
    args = ap.parse_args()
    result = check_linux(args.dtb.read_bytes(), args.hwh.read_bytes(), rf_profile=args.rf_profile)
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
