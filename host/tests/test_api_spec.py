"""接口描述 web/spec/api.json（网页「接口」页与在线调试用）与固件路由、假设备一致（契约测试，不碰真机）。"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = json.loads((ROOT / "web/spec/api.json").read_text(encoding="utf-8"))
ROUTE = re.compile(r'net_route\(HTTP_([A-Z]+),\s*"([^"]+)",\s*NET_AUTH_([A-Z]+)')
KERNEL_ONLY_COMPONENTS = {"stick_apps", "stick_hid", "stick_sd"}   # 恢复固件不链接这些组件
KERNEL_ONLY_FILES = {"net_pair.c"}                                  # 恢复固件不调 net_pair_start
APPS_SUB = ["start", "stop", "auto", "delete", "msg"]               # /v1/apps/* 由一个通配路由分发
FAKE_MISSING = {("POST", "/v1/debug/status")}                        # 假设备没做的（界面调试用，测试用不着）


def firmware_routes() -> dict:
    out = {}
    for f in (ROOT / "components").rglob("*.c"):
        comp = f.relative_to(ROOT / "components").parts[0]
        for m, p, auth in ROUTE.findall(f.read_text(encoding="utf-8")):
            kernel = comp in KERNEL_ONLY_COMPONENTS or f.name in KERNEL_ONLY_FILES
            paths = [f"/v1/apps/{s}" for s in APPS_SUB] if p == "/v1/apps/*" else [p]
            for q in paths:
                if q == "/":
                    continue   # 配网页 / 静态网页入口，不算接口
                out[(m, q)] = {"auth": auth.lower(), "kernel": kernel}
    return out


def spec_routes() -> dict:
    out = {}
    for g in SPEC["groups"]:
        for it in g["items"]:
            key = (it["m"], it["p"])
            assert key not in out, f"重复：{key}"
            out[key] = it
    return out


def test_spec_matches_firmware():
    fw, sp = firmware_routes(), spec_routes()
    assert set(sp) - set(fw) == set(), "api.json 里有、固件没有"
    assert set(fw) - set(sp) == set(), "固件有、api.json 没写（加到 web/spec/api.json）"
    for key, it in sp.items():
        assert it["auth"] == fw[key]["auth"], f"{key} 鉴权不一致"
        assert (it.get("only") == "kernel") == fw[key]["kernel"], f"{key} 只在内核标记不一致"


def test_spec_fields():
    for key, it in spec_routes().items():
        assert it["sum"] and len(it["sum"]) <= 80, key
        assert it.get("risk") in (None, "keys", "reboot", "offline", "data"), key
        assert it.get("resp", "json") in ("json", "text", "binary", "rgb565"), key
        body = it.get("body")
        assert body is None or isinstance(body, dict) or body in ("binary", "text", "form"), key
        for q in it.get("q", []):
            assert 2 <= len(q) <= 3 and q[0] and q[1], key


def test_fake_covers_spec(fake, key):
    """假设备认得 api.json 里的接口（不在的会回 404 not_found 且 message 是路径）。"""
    from stick.client import Client, StickError
    c = Client(fake.url, key, timeout=5)
    for (m, p), it in spec_routes().items():
        if it.get("prov") or (m, p) in FAKE_MISSING or it.get("risk") in ("reboot", "offline", "keys", "data"):
            continue
        if m != "GET":
            continue   # 只探 GET：不改假设备状态
        try:
            c.request(m, p + ("?path=/" if "path" in [q[0] for q in it.get("q", [])] else ""))
        except StickError as e:
            assert not (e.code == "not_found" and e.message == p), f"假设备不认 {m} {p}"
