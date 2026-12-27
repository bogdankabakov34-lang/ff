# -*- coding: utf-8 -*-
"""
Поиск ТВ и ТВ-приставок в локальной сети.

Используются два механизма:
  * SSDP/UPnP (UDP multicast) — отвечают почти все Smart TV и Android TV;
  * mDNS/Zeroconf (если установлен пакет zeroconf) — Android TV, Apple TV,
    Chromecast.

Для каждого найденного устройства пытаемся получить friendlyName/modelName
из его UPnP-описания, чтобы точнее определить производителя.
"""

import re
import socket
import time
import urllib.request
from urllib.parse import urlparse

SSDP_ADDR = "239.255.255.250"
SSDP_PORT = 1900
SSDP_TIMEOUT = 3.0

# Характерные порты (для уточнения типа устройства).
PORT_HINTS = {
    5555: "android",    # ADB over network (Android TV / Fire TV)
    5556: "android",
    8001: "samsung",    # Samsung Tizen remote (старый)
    8002: "samsung",    # Samsung Tizen remote (новый)
    3000: "lg",         # LG webOS
    3001: "lg",
    3689: "apple",      # DAAP / Apple TV
}

# Ключевые слова -> тип.
TYPE_KEYWORDS = [
    ("android", ("android", "google tv", "chromecast", "nvidia", "shield",
                 "mi box", "fire tv", "aftb", "aft", "firestick")),
    ("apple", ("apple", "appletv", "airplay", "raop")),
    ("samsung", ("samsung", "tizen")),
    ("lg", ("lg", "webos")),
]


def _guess_type(text):
    t = (text or "").lower()
    for kind, keys in TYPE_KEYWORDS:
        for k in keys:
            if k in t:
                return kind
    return None


def _read_xml_description(location, timeout=1.5):
    """Забрать UPnP-описание устройства и вытащить название/модель."""
    try:
        req = urllib.request.Request(location, headers={"User-Agent": "tv-control/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(64 * 1024).decode("utf-8", "ignore")
    except Exception:
        return {}
    out = {}
    for tag in ("friendlyName", "modelName", "manufacturer", "modelDescription"):
        m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", data, re.S)
        if m:
            out[tag] = m.group(1).strip()
    return out


def _check_port(ip, port, timeout=0.35):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def ssdp_scan(timeout=SSDP_TIMEOUT):
    """
    Вернуть список словарей {ip, location, server, friendly_name, model,
    manufacturer, type} по ответам SSDP.
    """
    msg = "\r\n".join([
        "M-SEARCH * HTTP/1.1",
        f"HOST: {SSDP_ADDR}:{SSDP_PORT}",
        'MAN: "ssdp:discover"',
        "MX: 2",
        "ST: ssdp:all",
        "", "",
    ])
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    except OSError:
        pass
    sock.settimeout(timeout)
    try:
        sock.sendto(msg.encode(), (SSDP_ADDR, SSDP_PORT))
    except OSError:
        sock.close()
        return []

    raw = {}
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            data, addr = sock.recvfrom(4096)
        except socket.timeout:
            break
        except OSError:
            break
        ip = addr[0]
        text = data.decode("utf-8", "ignore")
        headers = {}
        for line in text.split("\r\n"):
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().upper()] = v.strip()
        loc = headers.get("LOCATION", "")
        entry = raw.setdefault(ip, {
            "ip": ip,
            "location": loc,
            "server": headers.get("SERVER", ""),
            "usn": headers.get("USN", ""),
        })
        if not entry["location"]:
            entry["location"] = loc
        if not entry["server"]:
            entry["server"] = headers.get("SERVER", "")
    sock.close()

    devices = []
    for entry in raw.values():
        desc = _read_xml_description(entry["location"]) if entry["location"] else {}
        entry.update({
            "friendly_name": desc.get("friendlyName", ""),
            "model": desc.get("modelName", ""),
            "manufacturer": desc.get("manufacturer", ""),
        })
        kind = _guess_type(" ".join([
            entry["server"], entry["manufacturer"], entry["model"],
            entry["friendly_name"], entry["usn"],
        ]))
        entry["type"] = kind or "unknown"
        devices.append(entry)
    return devices


def mdns_scan(timeout=3.0):
    """Найти устройства через mDNS (если доступен zeroconf)."""
    try:
        from zeroconf import Zeroconf, ServiceBrowser, ServiceListener
    except Exception:
        return []

    results = []

    class _Listener(ServiceListener):
        def add_service(self, zc, type_, name):
            try:
                info = zc.get_service_info(type_, name)
            except Exception:
                return
            if not info:
                return
            addresses = []
            for a in info.addresses:
                try:
                    addresses.append(socket.inet_ntoa(a))
                except OSError:
                    continue
            if not addresses:
                return
            results.append({
                "ip": addresses[0],
                "port": info.port,
                "name": name,
                "type": _guess_type(name) or "unknown",
                "service": type_,
                "location": "",
                "server": "",
                "friendly_name": info.properties.get(b"fn", b"").decode("utf-8", "ignore"),
                "model": "",
                "manufacturer": "",
            })

        def remove_service(self, zc, type_, name):
            pass

        def update_service(self, zc, type_, name):
            pass

    services = [
        "_androidtvremote2._tcp.local.",
        "_googlecast._tcp.local.",
        "_airplay._tcp.local.",
        "_raop._tcp.local.",
        "_companion-link._tcp.local.",
        "_webostv._tcp.local.",
    ]
    zc = Zeroconf()
    try:
        listeners = [ServiceBrowser(zc, s) for s in services]
        time.sleep(timeout)
    finally:
        zc.close()
    return results


def enrich_with_ports(devices, timeout=0.35):
    """Уточнить тип по характерным портам (быстрая проверка)."""
    for d in devices:
        if d.get("type") not in (None, "unknown"):
            continue
        for port, kind in PORT_HINTS.items():
            if _check_port(d["ip"], port, timeout):
                d["type"] = kind
                d["hint_port"] = port
                break
    return devices


def scan_all(timeout=SSDP_TIMEOUT):
    """Полное сканирование: SSDP + mDNS, с объединением по IP."""
    devices = ssdp_scan(timeout)
    try:
        extra = mdns_scan(min(timeout, 3.0))
    except Exception:
        extra = []

    by_ip = {d["ip"]: d for d in devices}
    for d in extra:
        if d["ip"] in by_ip:
            base = by_ip[d["ip"]]
            if not base.get("type") or base.get("type") == "unknown":
                base["type"] = d.get("type") or base.get("type")
            for key in ("friendly_name", "model", "manufacturer"):
                if not base.get(key) and d.get(key):
                    base[key] = d[key]
        else:
            by_ip[d["ip"]] = d

    devices = list(by_ip.values())
    return enrich_with_ports(devices)


if __name__ == "__main__":
    import json
    print("Сканирую сеть...")
    for d in scan_all():
        print(json.dumps(d, ensure_ascii=False))
