"""找设备：先试上次的 IP，再 mDNS（_stick._tcp），最后 <id>.local。"""
from __future__ import annotations

import socket
import threading
import time
from typing import Optional

from .client import Client, StickError

SERVICE = "_stick._tcp.local."


def browse(timeout: float = 2.0) -> list[dict]:
    """mDNS 浏览，返回 [{id, ip, port, mode, ver, build, url}]。没网或 zeroconf 起不来时返回空。"""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except ImportError:
        return []
    found: dict[str, dict] = {}
    lock = threading.Lock()

    class Listener(ServiceListener):
        def _add(self, zc, type_, name):
            info = zc.get_service_info(type_, name, timeout=1500)
            if not info:
                return
            props = {}
            for k, v in (info.properties or {}).items():
                try:
                    props[k.decode()] = v.decode() if v is not None else ""
                except UnicodeDecodeError:
                    continue
            addrs = [a for a in info.parsed_addresses() if ":" not in a]
            if not addrs:
                return
            dev_id = props.get("id") or name.split(".")[0]
            with lock:
                found[dev_id] = {
                    "id": dev_id, "ip": addrs[0], "port": info.port,
                    "mode": props.get("mode"), "ver": props.get("ver"), "build": props.get("build"),
                    "url": f"http://{addrs[0]}:{info.port}",
                }

        def add_service(self, zc, type_, name):
            self._add(zc, type_, name)

        def update_service(self, zc, type_, name):
            self._add(zc, type_, name)

        def remove_service(self, zc, type_, name):
            pass

    try:
        zc = Zeroconf()
    except OSError:
        return []
    try:
        ServiceBrowser(zc, SERVICE, Listener())
        time.sleep(timeout)
    finally:
        zc.close()
    return sorted(found.values(), key=lambda d: d["id"])


def probe(url: str, dev_id: Optional[str] = None, timeout: float = 2.0) -> Optional[dict]:
    """GET /v1/info；编号对得上就返回 info。"""
    try:
        info = Client(url, timeout=timeout).info()
    except StickError:
        return None
    if dev_id and info.get("id") != dev_id:
        return None
    return info


def resolve(dev_id: str, last_ip: Optional[str] = None, timeout: float = 2.0) -> str:
    """返回能连上的 http://ip:port。"""
    if last_ip:
        url = last_ip if "://" in last_ip else f"http://{last_ip}"
        if probe(url, dev_id, timeout=1.5):
            return url
    for d in browse(timeout):
        if d["id"] == dev_id:
            return d["url"]
    try:
        ip = socket.gethostbyname(f"{dev_id}.local")
        url = f"http://{ip}"
        if probe(url, dev_id):
            return url
    except OSError:
        pass
    raise StickError("unreachable", f"找不到 {dev_id}：确认设备通电、和电脑在同一网络（或用 --url 指定）")
