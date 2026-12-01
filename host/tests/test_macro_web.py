"""网页积木编辑器与主机的宏规则一致：web/spec/keys.json 是 macro.web_tables() 生成的；对照样例
web/test/macro_vectors.json 两边结论相同（网页那边是 web/src/core/macro-v2.js，node --test）。"""
import json
from pathlib import Path

import pytest

from stick import macro

WEB = Path(__file__).resolve().parents[2] / "web"
_V = json.loads((WEB / "test/macro_vectors.json").read_text(encoding="utf-8"))
VECTORS = _V["cases"]
UPGRADES = _V["upgrade"]


def test_keys_json_up_to_date():
    cur = json.loads((WEB / "spec/keys.json").read_text(encoding="utf-8"))
    assert cur == json.loads(json.dumps(macro.web_tables(), ensure_ascii=False)), \
        'web/spec/keys.json 过期：uv run python -c "from stick import macro; macro.write_web_tables()"'


def test_vector_names_unique():
    for group in (VECTORS, UPGRADES):
        names = [c["name"] for c in group]
        assert len(names) == len(set(names))


@pytest.mark.parametrize("case", VECTORS, ids=[c["name"] for c in VECTORS])
def test_vectors_same_verdict(case):
    errs = macro.validate(case["doc"])
    assert (not errs) == case["ok"], errs


V1_KINDS_COVERED = {k for u in UPGRADES for s in (u["v1"].get("steps") or []) if isinstance(s, dict) for k in s}


def test_upgrade_vectors_cover_every_v1_kind():
    assert set(macro.V1_KINDS) <= V1_KINDS_COVERED


@pytest.mark.parametrize("case", UPGRADES, ids=[c["name"] for c in UPGRADES])
def test_upgrade_vectors(case):
    got = macro.upgrade(case["v1"])
    # 连键的顺序也一样（网页那边 JSON.stringify 比）
    assert json.dumps(got, ensure_ascii=False) == json.dumps(case["v2"], ensure_ascii=False)
    assert macro.upgrade(got) == got                 # 升级过的再升级不变
