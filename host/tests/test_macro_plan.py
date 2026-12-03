"""宏试走（webops.macro_plan / stick macro plan / stick_macro_plan）：不按键、不改当前宏，坏宏报 bad_macro。"""
import json
from pathlib import Path

import pytest

from stick import ops, webops
from stick.client import StickError

ROOT = Path(__file__).resolve().parents[2]

DOC = {"name": "试走样例", "mode": "loop", "steps": [
    {"tap": "S", "mods": ["ctrl"], "label": "保存"}, {"wait": 200},
    {"repeat": 3, "steps": [{"tap": "TAB"}, {"text": "hi"}]}]}


@pytest.fixture
def player(fake, client):
    ops.push(client, str(ROOT / "apps" / "macro"), start=False)
    return fake


def test_plan_by_name_and_doc(player, client):
    webops.macro_put(client, doc=DOC)
    r = webops.macro_plan(client, "试走样例", trace=3)
    assert r["ok"] and r["mode"] == "loop" and r["total"] == 2 + 3 * 2 and r["objects"] == 5
    assert len(r["trace"]) == 3
    assert player.dev.macro.get("state") != "running"          # 没有跑起来
    r2 = webops.macro_plan(client, doc={**DOC, "name": "不上传"})
    assert r2["ok"] and r2["total"] == 8


def test_plan_file_and_bad_macro(player, client, tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps(DOC, ensure_ascii=False), encoding="utf-8")
    assert webops.macro_plan(client, file=str(p))["total"] == 8
    with pytest.raises(StickError) as e:
        webops.macro_plan(client, doc={"name": "坏", "steps": [{"tap": "F13"}]})
    assert e.value.code == "bad_macro"


def test_plan_args(client):
    for kw in ({}, {"name": "a", "doc": DOC}, {"name": "a", "trace": 201}, {"doc": DOC, "sd": True}):
        with pytest.raises(StickError) as e:
            webops.macro_plan(client, **kw)
        assert e.value.code == "bad_args"
