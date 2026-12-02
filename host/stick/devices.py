"""已配对设备：secrets/devices.json（id → key、last_ip）。"""
from __future__ import annotations

import json
import time
from typing import Optional

from .client import StickError
from .paths import devices_file


def load() -> dict:
    p = devices_file()
    if not p.exists():
        return {"devices": {}}
    db = json.loads(p.read_text(encoding="utf-8"))
    db.setdefault("devices", {})
    return db


def save(db: dict) -> None:
    p = devices_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def add(dev_id: str, key_hex: str, ip: Optional[str] = None) -> dict:
    db = load()
    e = db["devices"].setdefault(dev_id, {})
    e["key"] = key_hex
    e["paired_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    if ip:
        e["last_ip"] = ip
    save(db)
    return e


def update_ip(dev_id: str, ip: str) -> None:
    db = load()
    e = db["devices"].get(dev_id)
    if e is not None and e.get("last_ip") != ip:
        e["last_ip"] = ip
        save(db)


def get(dev_id: str) -> Optional[dict]:
    return load()["devices"].get(dev_id)


def select(dev_id: Optional[str] = None) -> tuple[str, dict]:
    """按 -d 选设备：完整编号或唯一前缀 / 后缀；不给时只有一台就选它。"""
    devs = load()["devices"]
    if dev_id:
        if dev_id in devs:
            return dev_id, devs[dev_id]
        hits = [k for k in devs if k.startswith(dev_id) or k.endswith(dev_id)]
        if len(hits) == 1:
            return hits[0], devs[hits[0]]
        if not hits:
            raise StickError("unknown_device", f"没配对过 {dev_id}"
                              + (f"（已配对：{'、'.join(devs)}）" if devs else "")
                              + "：先配对（stick pair --wifi / stick_pair wifi=true）；列设备用 stick ls / stick_ls")
        raise StickError("ambiguous_device", f"{dev_id} 对得上多台：{', '.join(hits)}")
    if len(devs) == 1:
        k = next(iter(devs))
        return k, devs[k]
    if not devs:
        raise StickError("no_device", "还没有配对的设备：先配对（stick pair --wifi / stick_pair wifi=true；新板子 stick usb-flash）")
    raise StickError("ambiguous_device", f"有多台设备，指定一台（命令行 -d，MCP device=）：{', '.join(devs)}")
