"""网页积木编辑器与主机的宏规则一致：web/spec/keys.json 是 macro.web_tables() 生成的；对照样例
web/test/macro_vectors.json 两边结论相同（网页那边是 web/src/core/macro-format.js，node --test）。"""
import json
from pathlib import Path

import pytest

from stick import macro

WEB = Path(__file__).resolve().parents[2] / "web"
_V = json.loads((WEB / "test/macro_vectors.json").read_text(encoding="utf-8"))
VECTORS = _V["cases"]


def test_keys_json_up_to_date():
    cur = json.loads((WEB / "spec/keys.json").read_text(encoding="utf-8"))
    assert cur == json.loads(json.dumps(macro.web_tables(), ensure_ascii=False)), \
        'web/spec/keys.json 过期：uv run python -c "from stick import macro; macro.write_web_tables()"'


def test_vector_names_unique():
    names = [c["name"] for c in VECTORS]
    assert len(names) == len(set(names)) and "upgrade" not in _V


@pytest.mark.parametrize("case", VECTORS, ids=[c["name"] for c in VECTORS])
def test_vectors_same_verdict(case):
    errs = macro.validate(case["doc"])
    assert (not errs) == case["ok"], errs
