"""网页积木编辑器与主机的宏规则一致：web/spec/keys.json 是 macro.web_tables() 生成的；对照样例两边结论相同。"""
import json
from pathlib import Path

import pytest

from stick import macro

WEB = Path(__file__).resolve().parents[2] / "web"
VECTORS = json.loads((WEB / "test/macro_vectors.json").read_text(encoding="utf-8"))["cases"]


def test_keys_json_up_to_date():
    cur = json.loads((WEB / "spec/keys.json").read_text(encoding="utf-8"))
    assert cur == json.loads(json.dumps(macro.web_tables(), ensure_ascii=False)), \
        'web/spec/keys.json 过期：uv run python -c "from stick import macro; macro.write_web_tables()"'


@pytest.mark.parametrize("case", VECTORS, ids=[c["name"] for c in VECTORS])
def test_vectors_same_verdict(case):
    errs = macro.validate(case["doc"])
    assert (not errs) == case["ok"], errs
