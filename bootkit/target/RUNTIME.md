# Connect to Yuri over Ethernet

Yuri images include DHCP, IPv4 link-local addressing, Avahi service discovery and the DDS receive-only startup policy. After writing and booting the image, connect a cable and refresh **PlutoSDR** sources in SDR++. The advertised model is **LibreSDR Rev.5 (Yuri)**. An unknown serial remains unknown; the firmware does not invent one.

[简体中文](RUNTIME.zh-CN.md)

## DHCP first, automatic direct-link access next

`systemd-networkd` owns `eth0`. It requests a DHCPv4 lease and accepts DHCP DNS/NTP settings. When DHCP is unavailable, systemd 249 configures an IPv4 link-local address in `169.254.0.0/16` while continuing DHCP retries. This shares a subnet with a Windows Ethernet adapter using automatic IPv4/APIPA.

Once IPv4LL is present and no ordinary IPv4 address exists, a small timer-driven helper probes **192.168.1.10** for duplicates and adds **192.168.1.10/24** as a compatibility address. It keeps IPv4LL, adds no default gateway and starts no DHCP server. The helper removes only its labelled secondary when a DHCP/manual address becomes available or the cable loses carrier. A conflicting fixed address is left unused; IPv4LL remains available.

The timer first checks at 15 seconds after boot and then every 5 seconds after each check. DHCP/IPv4LL negotiation determines when fallback becomes usable; the timer does not impose a DHCP timeout. A DHCP lease arriving during an ARP probe is rechecked before assigning the secondary.

- Direct cable: configure the dedicated PC interface as `192.168.1.11/24` without a gateway, then refresh SDR++ or use `ip:192.168.1.10`. An APIPA-only PC cannot reach the advertised `192.168.1.10` compatibility address.
- Hostname: `libresdr-yuri.local`, on clients supporting mDNS.
- Jupyter: `http://jupyter.libresdr-yuri.local` (the existing HTTP endpoint redirects to 9090); `http://<reachable-board-address>:9090` also works.
- IIO service: `_iio._tcp`, TCP 30431; mDNS uses UDP 5353.

Use a trusted local network and change the image's default login password. A PC firewall or an isolated switch port can still prevent multicast discovery. Manually entering a reachable IIO URI distinguishes multicast discovery from IP connectivity.

### Address provenance

The [public LibreSDR firmware README](https://github.com/hz12opensource/libresdr/blob/main/README.md) documents RJ45 **192.168.1.10** and explicitly describes itself as an unofficial port. This is the compatibility address, not a manufacturer certification.

The pinned [Tezuka S40network](https://github.com/F5OEO/tezuka_fw/blob/49403b9899903cd740a6e0286af5f82098d51023/board/tezuka/common/overlay_base/etc/init.d/S40network) assigns **192.168.2.1 to USB `usb0`**, while RJ45 uses DHCP when `ipaddr_eth` is empty. Yuri does not copy the USB address onto Ethernet. [systemd 249 documentation](https://www.freedesktop.org/software/systemd/man/249/systemd.network.html#LinkLocalAddressing=) specifies the DHCP/IPv4LL retry behavior used here.

## Initial time and release identity

The build reads the repository's `release.json` and seeds `fake-hwclock` with **2026-12-11 00:00:00 UTC**. Its existing load operation advances an older clock but does not force a newer clock backward. The normal save-on-shutdown/hourly policy retains later time. `systemd-timesyncd` starts after that load and can obtain accurate time from NTP. No service resets the date to the release date on every boot.

```sh
cat /etc/os-release
cat /etc/pynq-libresdr-release
uname -a
```

The display name is `PYNQ-LibreSDR 0.1.0-rc.2 (Yuri)`. `ID=pynqlinux`, `VERSION_ID=3.0` and `UBUNTU_CODENAME=jammy` retain the PYNQ/Ubuntu base contract. `VARIANT_ID=pynq-libresdr`, `BUILD_ID` and the dedicated release file identify this distribution. `uname -a` includes the `libresdr-yuri` hostname and the real kernel release; module ABI names are not renamed.

## Inspect a running board

```sh
ip -4 address show dev eth0
networkctl status eth0
systemctl status iiod avahi-daemon libresdr-network-fallback.timer --no-pager
journalctl -u libresdr-network-fallback.service --no-pager
sudo python3 /usr/local/share/libresdr/rx_only.py verify
```

The shipped network configuration is `/etc/systemd/network/10-libresdr.network`; `/etc/network/interfaces.d/libresdr` deliberately has no `eth0` stanza. Do not run a second DHCP client on `eth0`.

## Validation status

**VERIFIED — offline:** generated overlay identity/time/network ownership; deterministic DHCP/fallback races; existing DDS and discovery regressions; real address add/remove, reconnect and ARP-conflict transactions in an isolated Linux network namespace; the pinned fake-hwclock script with a fake date command preserves newer and saved times.

**PENDING — board:** cold boot, real DHCP negotiation and cable reconnection, PC SDR++ discovery, DDS startup state and RF reception. The namespace test injects DHCP/IPv4LL addresses; it is not a board boot or a DHCP-server integration test.
