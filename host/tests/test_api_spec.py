"""接口定义 web/spec/openapi.json（OpenAPI 3.1）与固件路由、假设备、hidtl 一致（契约测试，不碰真机）。

约定见 openapi.json 的 info.description；生成部分：uv run --project host python -m stick.apispec。
COMPLETE 里的组（tag 的 x-id）已写全，测试对它们严格：每个字段有说明、示例打假设备、回复符合回复结构。
补全一组就把它的 x-id 加进 COMPLETE（必要时在 SETUP 里写这组示例打假设备前要做的准备）。
示例的查询参数：请求体示例对象里的 x-query（这个示例的完整查询参数）；没有请求体的接口用各参数的 example。
"""
import copy
import json
import re
import time
import urllib.parse
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from stick import apispec, hidtl, ops

ROOT = Path(__file__).resolve().parents[2]
SPEC = apispec.load()
ROUTE = re.compile(r'net_route\(HTTP_([A-Z]+),\s*"([^"]+)",\s*NET_AUTH_([A-Z]+)')
KERNEL_ONLY_COMPONENTS = {"stick_apps", "stick_hid", "stick_sd"}   # 恢复固件不链接这些组件
KERNEL_ONLY_FILES = {"net_pair.c"}                                  # 恢复固件不调 net_pair_start
APPS_SUB = ["start", "stop", "auto", "delete", "msg"]               # /v1/apps/* 由一个通配路由分发
FAKE_MISSING: set = set()                                            # 假设备没做的接口
COMPLETE = {"hid", "wifi", "debug", "device", "pair", "apps", "screen", "fs", "sd", "ota"}  # 已写全的组（tag 的 x-id）
TEXT_KEYS = ("summary", "description", "title")
NO_DESCEND = {"value", "example", "default", "const", "enum", "x-records", "x-codes", "x-bits", "x-en"}
URN = "urn:keyling:openapi"
REGISTRY = Registry().with_resource(URN, Resource(contents=SPEC, specification=DRAFT202012))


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
    """(方法大写, 路径) → (路径, 方法小写, 接口对象)。"""
    out = {}
    for p, m, op in apispec.operations(SPEC):
        out[(m.upper(), p)] = (p, m, op)
    return out


def auth_of(op: dict) -> str:
    return "open" if op.get("security", SPEC.get("security")) == [] else "hmac"


def tag_ids() -> dict:
    return {t["name"]: t["x-id"] for t in SPEC["tags"]}


def group_of(op: dict) -> str:
    return tag_ids()[op["tags"][0]]


def ptr(*parts) -> str:
    return "".join("/" + str(x).replace("~", "~0").replace("/", "~1") for x in parts)


def validator(pointer: str) -> Draft202012Validator:
    return Draft202012Validator({"$ref": f"{URN}#{pointer}"}, registry=REGISTRY)


def errors(pointer: str, value) -> list:
    return [f"{'/'.join(map(str, e.absolute_path)) or '(根)'}：{e.message}" for e in validator(pointer).iter_errors(value)]


def resolve(ref: str):
    assert ref.startswith("#/"), ref
    node = SPEC
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


# ---------------- 与固件、假设备对得上（原有检查） ----------------

def test_spec_matches_firmware():
    fw, sp = firmware_routes(), spec_routes()
    assert set(sp) - set(fw) == set(), "openapi.json 里有、固件没有"
    assert set(fw) - set(sp) == set(), "固件有、openapi.json 没写（加到 web/spec/openapi.json）"
    for key, (_, _, op) in sp.items():
        assert auth_of(op) == fw[key]["auth"], f"{key} 鉴权不一致"
        assert (op.get("x-only") == "kernel") == fw[key]["kernel"], f"{key} 只在内核标记不一致"


def test_spec_fields():
    names = [t["name"] for t in SPEC["tags"]]
    assert len(set(names)) == len(names) and len({t["x-id"] for t in SPEC["tags"]}) == len(names)
    assert COMPLETE <= set(tag_ids().values())
    ids = set()
    for key, (_, _, op) in spec_routes().items():
        assert op["summary"] and len(op["summary"]) <= 80, key
        assert len(op["tags"]) == 1 and op["tags"][0] in names, key
        assert op["operationId"] not in ids, key
        ids.add(op["operationId"])
        assert op.get("x-risk") in (None, "keys", "reboot", "offline", "data"), key
        assert op.get("x-resp", "json") in ("json", "text", "binary", "rgb565"), key
        assert op.get("x-only") in (None, "kernel", "prov"), key
        assert op.get("security", SPEC["security"]) in ([], [{"stickHmac": []}]), key
        assert "200" in op["responses"] and op["responses"]["default"] == {"$ref": "#/components/responses/Error"}, key
        body = op.get("requestBody")
        if body:
            assert set(body["content"]) <= {"application/json", "application/octet-stream", "text/plain",
                                            "application/x-www-form-urlencoded"}, key
        for prm in op.get("parameters", []):
            assert prm["in"] == "query" and prm["name"] and prm["description"] and "schema" in prm, key


def test_fake_covers_spec(fake, key):
    """假设备认得 openapi.json 里的接口（不在的会回 404 not_found 且 message 是路径）。"""
    from stick.client import Client, StickError
    c = Client(fake.url, key, timeout=5)
    for (m, p), (_, _, op) in spec_routes().items():
        if op.get("x-only") == "prov" or (m, p) in FAKE_MISSING or op.get("x-risk") in ("reboot", "offline", "keys", "data"):
            continue
        if m != "GET":
            continue   # 只探 GET：不改假设备状态
        try:
            c.request(m, p + ("?path=/" if "path" in [q["name"] for q in op.get("parameters", [])] else ""))
        except StickError as e:
            assert not (e.code == "not_found" and e.message == p), f"假设备不认 {m} {p}"


# ---------------- 定义本身 ----------------

def test_generated_up_to_date():
    assert apispec.refresh(copy.deepcopy(SPEC)) == SPEC, \
        "web/spec/openapi.json 的生成部分过期：uv run --project host python -m stick.apispec"
    gen = apispec.generated_schemas()
    k87 = set(SPEC["components"]["schemas"]["KeyName87"]["enum"])
    ext = set(SPEC["components"]["schemas"]["KeyNameExtended"]["enum"])
    assert {hidtl.KEYS[n] for n in k87} == hidtl.KEYS_87 and k87 | ext == set(hidtl.KEYS) and not k87 & ext
    assert set(gen) <= set(SPEC["components"]["schemas"])


def test_file_format():
    """键序与缩进同 apispec.dumps（手改后跑一遍生成命令就规整了）。"""
    raw = apispec.SPEC_PATH.read_text(encoding="utf-8")
    assert raw == apispec.dumps(SPEC), "openapi.json 格式不规整：uv run --project host python -m stick.apispec"


def test_schemas_valid():
    for name, s in SPEC["components"]["schemas"].items():
        Draft202012Validator.check_schema(s)


def test_refs_resolve():
    def walk(n):
        if isinstance(n, dict):
            if isinstance(n.get("$ref"), str):
                resolve(n["$ref"])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(SPEC)
    used = apispec.schemas_used(SPEC, [SPEC["paths"], SPEC["components"]["responses"]])
    unused = set(SPEC["components"]["schemas"]) - used
    assert not unused, f"components/schemas 里没人引用的：{sorted(unused)}"


def test_bilingual():
    """凡有中文 summary / description / title（标签还有 name）的对象，x-en 里都有同名的英文。"""
    bad = []

    def walk(n, where):
        if isinstance(n, dict):
            keys = [k for k in TEXT_KEYS if isinstance(n.get(k), str)]
            if where.startswith("/tags/"):
                keys.append("name")
            en = n.get("x-en") or {}
            for k in keys:
                if not (isinstance(en.get(k), str) and en[k].strip()):
                    bad.append(f"{where} 缺 x-en.{k}")
            for k, v in n.items():
                if k not in NO_DESCEND:
                    walk(v, where + ptr(k))
        elif isinstance(n, list):
            for i, v in enumerate(n):
                walk(v, where + ptr(i))
    walk(SPEC, "")
    assert not bad, "\n".join(bad)


def _examples():
    """(位置, 媒体类型, 结构的 JSON 指针, 示例名, 示例对象)：请求体与回复里的全部示例。"""
    for p, m, op in apispec.operations(SPEC):
        places = [("requestBody", op.get("requestBody", {}))]
        places += [(f"responses/{s}", r) for s, r in op["responses"].items() if "content" in r]
        for where, obj in places:
            for mt, media in obj.get("content", {}).items():
                base = ptr("paths", p, m, *where.split("/"), "content", mt)
                for name, ex in media.get("examples", {}).items():
                    yield f"{m.upper()} {p} {where} {name}", mt, base + "/schema", name, ex


def test_examples_match_schema():
    for where, mt, schema_ptr, name, ex in _examples():
        if mt == "application/json":
            errs = errors(schema_ptr, ex["value"])
            assert not errs, f"{where}：\n" + "\n".join(errs)
        elif mt == "application/octet-stream" and "x-records" in ex:
            ops = {v: k for k, v in hidtl.OP_NAMES.items()}
            recs = [hidtl.Rec(r["dt"], ops[r["op"]], r["a"], r["b"], r["c"]) for r in ex["x-records"]]
            raw = bytes.fromhex(ex["value"].replace(" ", ""))
            assert raw == hidtl.encode(recs), f"{where}：value 与 x-records 不一致"
            assert re.fullmatch(r"[0-9a-f]{12}( [0-9a-f]{12})*", ex["value"]), where


def _error_codes_in_source() -> str:
    text = [f.read_text(encoding="utf-8", errors="replace")
            for f in (ROOT / "components").rglob("*") if f.suffix in (".c", ".h")]
    text.append((ROOT / "host/stick/fake.py").read_text(encoding="utf-8"))
    return "\n".join(text)


def test_errors_exist():
    """x-errors 里写的错误代码在固件源码或假设备里真有；写了示例名的，示例真在。"""
    src = _error_codes_in_source()
    entries = [("components", code, e) for code, e in SPEC["components"]["x-errors"].items()]
    for p, m, op in apispec.operations(SPEC):
        entries += [(f"{m.upper()} {p}", code, e) for code, e in op.get("x-errors", {}).items()]
        for code, e in op.get("x-errors", {}).items():
            if "example" in e:
                exs = op.get("requestBody", {}).get("content", {})
                assert any(e["example"] in media.get("examples", {}) for media in exs.values()), \
                    f"{m.upper()} {p} x-errors.{code}.example：没有示例 {e['example']}"
    for where, code, e in entries:
        assert f'"{code}"' in src, f"{where}：错误代码 {code} 在固件与假设备里都没有"
        assert isinstance(e["status"], int) and 400 <= e["status"] <= 599 and e["description"], f"{where} {code}"


# ---------------- 写全的组：严格 ----------------

def _complete_ops():
    return [(p, m, op) for p, m, op in apispec.operations(SPEC) if group_of(op) in COMPLETE]


def _described(schema: dict) -> bool:
    if schema.get("description"):
        return True
    return "$ref" in schema and bool(resolve(schema["$ref"]).get("description"))


def test_complete_groups_fully_described():
    bad = []
    for p, m, op in _complete_ops():
        where = f"{m.upper()} {p}"
        if not op.get("description"):
            bad.append(f"{where}：缺 description")
        if "x-errors" not in op:
            bad.append(f"{where}：缺 x-errors（没有专属错误写 {{}}）")
        ok = op["responses"]["200"]
        if "$ref" in ok:
            bad.append(f"{where}：200 回复用的是通用的 components/responses，写出这个接口自己的说明与结构")
        elif not all(media.get("schema") for media in ok.get("content", {}).values()):
            bad.append(f"{where}：200 回复没有结构")
        body = op.get("requestBody")
        if body:
            for mt, media in body["content"].items():
                if not media.get("examples"):
                    bad.append(f"{where}：请求体 {mt} 没有示例")
                if media.get("schema") in (None, {"type": "object"}):
                    bad.append(f"{where}：请求体 {mt} 没有结构")
        for prm in op.get("parameters", []):
            if not _described(prm["schema"]) and "type" not in prm["schema"]:
                bad.append(f"{where}：参数 {prm['name']} 没有类型")
        # 这组用到的结构：每个字段都有说明
        for name in apispec.schemas_used(SPEC, op):
            def walk(n, at):
                if isinstance(n, dict):
                    for k, v in (n.get("properties") or {}).items():
                        if not _described(v):
                            bad.append(f"{at}.{k}：缺 description")
                    for k, v in n.items():
                        if k not in NO_DESCEND:
                            walk(v, at)
                elif isinstance(n, list):
                    for v in n:
                        walk(v, at)
            walk(SPEC["components"]["schemas"][name], name)
    assert not bad, "\n".join(sorted(set(bad)))


def _put_sd(fake, path: str, data: bytes) -> None:
    dev = fake.dev
    with dev.lock:
        parts = path.strip("/").split("/")
        for i in range(1, len(parts)):
            dev.sd_dirs.add("/" + "/".join(parts[:i]))
        dev.sd_files[path] = data


def _arm(c) -> None:
    c.post_json("/v1/hid/arm", {"seconds": 60})


def _setup_play(c, fake, body) -> None:
    _arm(c)
    _put_sd(fake, body["path"], hidtl.encode(hidtl.from_actions([{"tap": "F13"}, {"wait": 20}, {"tap": "F14"}], keyset="full")))


def _setup_forget(c, fake, body) -> None:
    """忘记一个：先让假设备记住示例里的网络。"""
    if body and body.get("ssid"):
        with fake.dev.lock:
            fake.dev.wifi_known.append({"ssid": body["ssid"], "pass": "", "channel": 1, "last_ok": int(time.time())})


def _setup_pair_query(c, fake, body) -> str:
    r = c.request("POST", "/v1/pair", json_body={"name": "pytest"}, auth=False).json()
    return f"?id={r['id']}"


def _push(c, *apps) -> None:
    for a in apps:
        ops.push(c, str(ROOT / "apps" / a), start=False)


def _setup_macro(c, fake, body) -> None:
    """宏播放器在跑，设备上有宏「每日签到」（示例里用的名字）。"""
    _push(c, "macro")
    with fake.dev.lock:
        fake.dev.mkdirs("/data/macro")
        fake.dev.files["/data/macro/每日签到.json"] = json.dumps(
            {"steps": [{"tap": "F5"}]}, ensure_ascii=False).encode("utf-8")
    c.app_start("macro")


def _put_fs(fake, path: str, data: bytes) -> None:
    with fake.dev.lock:
        fake.dev.mkdirs(path.rsplit("/", 1)[0])
        fake.dev.files[path] = data


def _set(fake, **kw) -> None:
    with fake.dev.lock:
        for k, v in kw.items():
            setattr(fake.dev, k, v)


def _pending(fake) -> None:
    with fake.dev.lock:
        fake.dev.slots[fake.dev.running]["state"] = "pending"


def _kernel_b(fake) -> None:
    with fake.dev.lock:
        fake.dev.slots["kernel_b"] = {"project": "stick_kernel", "version": "0.1.0", "build": "b0b0b0b000000001",
                                      "state": "valid"}


def _setup_timeline(c, f, b):
    """手柄记录（op 11–17）的示例只在 USB 模式 xinput 里能发。"""
    raw = bytes.fromhex(b.replace(" ", ""))
    if any(11 <= raw[i + 2] <= 17 for i in range(0, len(raw), 6)):
        f.dev.usb_mode = "xinput"
    _arm(c)


# 写全的组的示例打假设备前要做的准备：(方法, 路径) → fn(client, fake, 请求体)；返回字符串时当查询串接在路径后
SETUP = {
    ("POST", "/v1/hid"): lambda c, f, b: _arm(c),
    ("POST", "/v1/hid/timeline"): _setup_timeline,
    ("POST", "/v1/hid/pad_probe"): lambda c, f, b: (setattr(f.dev, "usb_mode", "xinput"), _arm(c)) and None,   # 只在 xinput
    ("POST", "/v1/hid/play_file"): _setup_play,
    ("POST", "/v1/wifi/forget"): _setup_forget,
    ("GET", "/v1/pair"): _setup_pair_query,
    ("POST", "/v1/apps/start"): lambda c, f, b: _push(c, "clock", "macro"),
    ("POST", "/v1/apps/auto"): lambda c, f, b: _push(c, "clock"),
    ("POST", "/v1/apps/delete"): lambda c, f, b: _push(c, "hello"),
    ("POST", "/v1/apps/msg"): _setup_macro,
    ("GET", "/v1/fs"): lambda c, f, b: _put_fs(f, "/apps/clock/main.lua", b"print(1)\n"),
    ("DELETE", "/v1/fs"): lambda c, f, b: _put_fs(f, "/apps/_try/main.lua", b"print(1)\n"),
    ("GET", "/v1/sd/list"): lambda c, f, b: _put_sd(f, "/stick/macros/a.tl", b"\0" * 6),
    ("GET", "/v1/sd"): lambda c, f, b: _put_sd(f, "/stick/macros/a.tl", bytes(300000)),
    ("PUT", "/v1/sd"): lambda c, f, b: _put_sd(f, "/stick/macros/big.tl~", bytes(262144)),   # last_chunk 续传
    ("DELETE", "/v1/sd"): lambda c, f, b: _put_sd(f, "/stick/macros/old.tl", b"\0" * 6),
    ("POST", "/v1/ota/confirm"): lambda c, f, b: _pending(f),
    ("POST", "/v1/ota/rollback"): lambda c, f, b: _kernel_b(f),
    ("GET", "/v1/crash"): lambda c, f, b: _set(f, crash=b"\x7fELF" + bytes(60)),
}


def _query(op: dict, ex) -> dict:
    """示例的查询参数：示例对象里的 x-query；没有就用各参数的 example。"""
    if ex and "x-query" in ex:
        return ex["x-query"]
    return {q["name"]: q["example"] for q in op.get("parameters", []) if "example" in q}


def test_query_examples_match_schema():
    """参数的 example 与示例的 x-query：参数名都声明过、值符合参数的结构、x-query 带齐必填参数。"""
    bad = []
    for p, m, op in apispec.operations(SPEC):
        prms = {q["name"]: i for i, q in enumerate(op.get("parameters", []))}
        sets = [("parameters", _query(op, None), False)]
        for mt, media in op.get("requestBody", {}).get("content", {}).items():
            sets += [(name, ex["x-query"], True) for name, ex in media.get("examples", {}).items() if "x-query" in ex]
        for where, q, full in sets:
            for k, v in q.items():
                if k not in prms:
                    bad.append(f"{m.upper()} {p} {where}：没有参数 {k}")
                    continue
                bad += [f"{m.upper()} {p} {where}.{k}：{e}" for e in errors(ptr("paths", p, m, "parameters", prms[k], "schema"), v)]
            if full:
                bad += [f"{m.upper()} {p} {where}：缺必填参数 {q2['name']}"
                        for q2 in op.get("parameters", []) if q2["required"] and q2["name"] not in q]
    assert not bad, "\n".join(bad)


def _calls():
    """写全的组里每个接口的每个请求体示例；没有请求体（或可省）的再空体调一次。"""
    out = []
    for p, m, op in _complete_ops():
        if op.get("x-only") == "prov":
            continue
        body = op.get("requestBody")
        if body:
            for mt, media in body["content"].items():
                for name, ex in media.get("examples", {}).items():
                    out.append(pytest.param(p, m, mt, ex, id=f"{m.upper()} {p} {name}"))
        if not body or not body.get("required"):
            out.append(pytest.param(p, m, None, None, id=f"{m.upper()} {p}"))
    return out


@pytest.mark.parametrize("path,method,mt,ex", _calls())
def test_complete_examples_against_fake(fake, key, path, method, mt, ex):
    """示例打假设备：回 200，回复符合 200 的回复结构。"""
    from stick.client import Client
    c = Client(fake.url, key, timeout=5)
    op = SPEC["paths"][path][method]
    value = ex["value"] if ex else None
    setup = SETUP.get((method.upper(), path))
    extra = setup(c, fake, value) if setup else None
    q = _query(op, ex)
    uri = path + ("?" + urllib.parse.urlencode({k: str(v) for k, v in q.items()}, safe="/") if q else "")
    if isinstance(extra, str):   # 准备函数给的查询参数（如配对的 id）
        uri += ("&" if "?" in uri else "?") + extra.lstrip("?")
    if mt == "application/json":
        r = c.request(method, uri, json_body=value)
    elif mt == "application/octet-stream":
        r = c.request(method, uri, body=bytes.fromhex(value.replace(" ", "")) * ex.get("x-repeat", 1),
                      headers={"Content-Type": "application/octet-stream"})
    elif mt == "text/plain":
        r = c.request(method, uri, body=value.encode("utf-8"), headers={"Content-Type": "text/plain; charset=utf-8"})
    else:
        assert mt is None, f"还不会打 {mt} 的示例"
        r = c.request(method, uri)
    ok = op["responses"]["200"]
    for h in ok.get("headers", {}):
        assert h.lower() in {k.lower() for k in r.headers}, f"{method.upper()} {path} 回复缺头 {h}"
    if op.get("x-resp"):
        assert r.status == 200, f"{method.upper()} {path}"
        assert r.headers.get("content-type", "").split(";")[0] in ok["content"], f"{method.upper()} {path} 媒体类型"
        return   # 不是 JSON（text / binary / rgb565）：只核状态、头与媒体类型
    if "$ref" in ok:
        pointer = ok["$ref"][1:] + "/content/application~1json/schema"
    else:
        pointer = ptr("paths", path, method, "responses", "200", "content", "application/json", "schema")
    errs = errors(pointer, r.json())
    assert not errs, f"{method.upper()} {path} 回复 {r.json()}：\n" + "\n".join(errs)


def test_guides_point_at_real_endpoints_and_valid_examples():
    """指南（x-guides：手柄、宏）：每一步指向的端点存在，手柄示例的字节在 xinput 模式里合法，宏示例过校验，中英文都有。"""
    from stick import apiguides, hidtl, macro
    assert SPEC["x-guides"] == apiguides.guides(), "重新生成：python -m stick.apispec"
    routes = spec_routes()
    for g in SPEC["x-guides"]:
        assert g["id"] and g["title"] and g["description"] and all(g["x-en"].get(k) for k in ("title", "summary", "description")), g["id"]
        for i, st in enumerate(g["steps"]):
            where = f"{g['id']} 第 {i + 1} 步"
            assert st["title"] and st["description"] and st["x-en"]["title"] and st["x-en"]["description"], where
            req = st["request"]
            assert (req["method"], req["path"]) in routes, where
            names = {p["name"] for p in routes[(req["method"], req["path"])][2].get("parameters", [])}
            assert set(req.get("query", {})) <= names, where
            if req.get("media") == "binary":
                recs = hidtl.decode(bytes.fromhex(req["body"].replace(" ", "")))
                assert hidtl.mode_error(recs, "xinput") is None, where
                assert [hidtl.OP_NAMES[r.op] for r in recs] == [r["op"] for r in req["records"]], where
            body = req.get("body")
            doc = body.get("data", {}).get("doc") if isinstance(body, dict) and "data" in body else body if req["path"] == "/v1/fs" else None
            if isinstance(doc, dict):
                assert macro.check(doc) == [], where
        assert g["group"]["name"] and g["group"]["x-en"]["name"] and g["group"]["after"] in tag_ids().values(), g["id"]
        for o in g["ops"]:                                    # 组里列的接口都在，指定的示例也在
            assert (o["method"], o["path"]) in routes, (g["id"], o)
            op = routes[(o["method"], o["path"])][2]
            if "example" in o:
                exs = {k for media in op["requestBody"]["content"].values() for k in media.get("examples", {})}
                assert o["example"] in exs, (g["id"], o)
            assert set(o.get("query", {})) <= {p["name"] for p in op.get("parameters", [])}, (g["id"], o)
    for name, ex in SPEC["paths"]["/v1/hid/timeline"]["post"]["requestBody"]["content"]["application/octet-stream"]["examples"].items():
        if name.startswith("pad_"):
            assert ex == apiguides.timeline_pad_examples()[name]
