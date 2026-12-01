"""docs/interfaces.md 里由 web/spec/openapi.json 生成的区块（stick.apidoc）：最新、覆盖全部接口、标记成对。"""
from stick import apidoc, apispec


def _doc():
    return apispec.load()


def _text():
    return apidoc.DOC_PATH.read_text(encoding="utf-8")


def test_blocks_up_to_date():
    text = _text()
    assert apidoc.update(text, _doc()) == text, \
        "docs/interfaces.md 的生成区块过时了：uv run --project host python -m stick.apidoc"


def test_every_operation_listed():
    doc = _doc()
    have = apidoc.covered(_text(), doc)
    missing = [f"{m.upper()} {p}" for p, m, _ in apispec.operations(doc) if (p, m) not in have]
    assert not missing, "这些接口没出现在 docs/interfaces.md 的任何接口表里（加进某个 ops 区块）：" + "、".join(missing)


def test_markers_paired():
    text = _text()
    assert text.count(apidoc.BEGIN) == len(apidoc.blocks(text)) == text.count(apidoc.END)
    assert len(apidoc.blocks(text)) >= 8


def test_selectors_valid():
    doc = _doc()
    for sel in apidoc.blocks(_text()):
        assert apidoc.render(doc, sel).strip()


def test_ops_table_shape():
    doc = _doc()
    out = apidoc.render(doc, "ops /v1/hid/arm GET /v1/info")
    lines = out.strip().splitlines()
    assert lines[0] == "| 方法 路径 | 鉴权 | 范围 | 说明 |"
    assert lines[2].startswith("| GET /v1/info | 开放 |")          # 按 openapi.json 的顺序
    assert lines[3].startswith("| POST /v1/hid/arm | HMAC | 只在内核 |")
    assert all(ln.count(" | ") == 3 for ln in lines[2:])          # 说明里的竖线已转义


def test_actions_and_names():
    doc = _doc()
    acts = apidoc.render(doc, "actions")
    for key in ("tap", "down", "up", "text", "move", "click", "press", "release", "wheel", "hwheel", "media", "wait"):
        assert f'`{{"{key}":' in acts, key
    names = apidoc.render(doc, "names")
    for name in apidoc.NAME_TABLES:
        assert f"`{name}`" in names
    assert "`F13`" in names and "`volume_up`" in names
