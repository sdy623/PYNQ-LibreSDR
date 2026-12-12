"""Generate Yuri's offline image policy from the repository release metadata."""
from datetime import datetime, timezone
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RELEASE = HERE.parents[1] / "release.json"

NETWORK = """# systemd 249: DHCP is retried while IPv4LL provides direct-link access.
[Match]
Name=eth0

[Link]
RequiredForOnline=no

[Network]
DHCP=ipv4
LinkLocalAddressing=ipv4
IPv6AcceptRA=no
MulticastDNS=no

[DHCPv4]
UseDNS=yes
UseNTP=yes
UseHostname=no
ClientIdentifier=mac
"""

FALLBACK_SERVICE = """[Unit]
Description=LibreSDR direct-link compatibility IPv4
After=systemd-networkd.service
Wants=systemd-networkd.service
ConditionPathExists=/proc/device-tree/compatible

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -B /usr/local/share/libresdr/network_fallback.py
TimeoutStartSec=15
"""

FALLBACK_TIMER = """[Unit]
Description=Reconcile LibreSDR direct-link IPv4 with DHCP

[Timer]
OnBootSec=15s
OnUnitInactiveSec=5s
AccuracySec=1s
Unit=libresdr-network-fallback.service

[Install]
WantedBy=timers.target
"""


def release():
    data = json.loads(RELEASE.read_text(encoding="utf-8-sig"))
    if (data["project"], data["ubuntu_codename"], data["architecture"]) != ("PYNQ-LibreSDR", "jammy", "armhf"):
        raise ValueError("unsupported Yuri rootfs base")
    return data


def epoch():
    return int(datetime.fromisoformat(release()["initial_time_utc"].replace("Z", "+00:00")).timestamp())


def payloads():
    data = release()
    pretty = f'{data["project"]} {data["version"]} ({data["codename"]})'
    saved_time = datetime.fromtimestamp(epoch(), timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    # PynqLinux 3.0 is the OS base. Yuri is a named variant with an independent
    # BUILD_ID; retain package/base detection used by PYNQ and repair tools.
    os_release = (f'NAME="{data["project"]}"\nVERSION="3.0 ({data["codename"]})"\n'
        'ID=pynqlinux\nID_LIKE=ubuntu\nVERSION_ID="3.0"\n'
        f'PRETTY_NAME="{pretty}"\nVERSION_CODENAME={data["codename"]}\n'
        f'VARIANT="{data["project"]}"\nVARIANT_ID=pynq-libresdr\nBUILD_ID={data["version"]}\n'
        f'PYNQ_LIBRESDR_VERSION={data["version"]}\nPYNQ_VERSION={data["pynq_version"]}\n'
        'UBUNTU_CODENAME=jammy\nHOME_URL="https://github.com/sdy623/PYNQ-LibreSDR"\n')
    values = {
        "etc/os-release": os_release,
        "etc/pynq-libresdr-release": json.dumps(data, indent=2) + "\n",
        "etc/issue": pretty + " \\n \\l\n\n",
        "etc/issue.net": pretty + "\n",
        "etc/hostname": "libresdr-yuri\n",
        "etc/hosts": "127.0.0.1 localhost\n127.0.1.1 libresdr-yuri\n::1 localhost ip6-localhost ip6-loopback\n",
        "etc/network/interfaces.d/libresdr": "# eth0 is owned by systemd-networkd, not ifupdown/dhclient.\nauto lo\niface lo inet loopback\n",
        "etc/systemd/network/10-libresdr.network": NETWORK,
        "etc/systemd/system/libresdr-network-fallback.service": FALLBACK_SERVICE,
        "etc/systemd/system/libresdr-network-fallback.timer": FALLBACK_TIMER,
        "etc/fake-hwclock.data": saved_time + "\n",
        "etc/default/fake-hwclock": "# Restore only if the saved time is newer. Do not set FORCE=force.\n",
        "etc/systemd/system/fake-hwclock.service.d/yuri.conf": "[Unit]\nBefore=systemd-timesyncd.service\n",
        "etc/systemd/system/avahi-daemon.service.d/libresdr.conf": "[Unit]\nAfter=systemd-networkd.service\n",
    }
    result = {name: value.encode() for name, value in values.items()}
    result["usr/local/share/libresdr/network_fallback.py"] = (HERE / "network_fallback.py").read_bytes()
    return result | patch_runtime_payloads()


def patch_runtime_payloads():
    patch = HERE.parent / 'releases/yuri-rc2'
    units = 'etc/systemd/system/'
    return {
        units + 'iiod.service.d/10-libresdr-tx-lo-off.conf': (patch / '10-libresdr-tx-lo-off.conf').read_bytes(),
        units + 'avahi-daemon.service.d/20-jupyter-alias.conf': (patch / '20-jupyter-alias.conf').read_bytes(),
        units + 'libresdr-jupyter-mdns.service': (patch / 'libresdr-jupyter-mdns.service').read_bytes(),
        'usr/local/share/libresdr/jupyter_mdns.py': (patch / 'jupyter_mdns.py').read_bytes(),
    }


def links():
    return {
        "etc/systemd/system/multi-user.target.wants/systemd-networkd.service": "/lib/systemd/system/systemd-networkd.service",
        "etc/systemd/system/sockets.target.wants/systemd-networkd.socket": "/lib/systemd/system/systemd-networkd.socket",
        "etc/systemd/system/dbus-org.freedesktop.network1.service": "/lib/systemd/system/systemd-networkd.service",
        "etc/systemd/system/multi-user.target.wants/systemd-resolved.service": "/lib/systemd/system/systemd-resolved.service",
        "etc/systemd/system/dbus-org.freedesktop.resolve1.service": "/lib/systemd/system/systemd-resolved.service",
        "etc/systemd/system/sysinit.target.wants/fake-hwclock.service": "/lib/systemd/system/fake-hwclock.service",
        "etc/systemd/system/sysinit.target.wants/systemd-timesyncd.service": "/lib/systemd/system/systemd-timesyncd.service",
        "etc/systemd/system/timers.target.wants/libresdr-network-fallback.timer": "/etc/systemd/system/libresdr-network-fallback.timer",
        "etc/resolv.conf": "/run/systemd/resolve/stub-resolv.conf",
    }
