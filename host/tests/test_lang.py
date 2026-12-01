import pytest

from stick import ops
from stick.client import StickError


def test_lang_show_and_set(client):
    r = ops.lang(client)
    assert r["lang"] == "zh" and r["chosen"] is False and r["langs"] == ["zh", "en"]
    r = ops.lang(client, "en")
    assert r["lang"] == "en" and r["chosen"] is True and r["changed"] is True
    assert ops.lang(client, "en")["changed"] is False
    assert client.info()["lang"] == "en"


def test_lang_rejects_unknown(client):
    with pytest.raises(StickError) as e:
        ops.lang(client, "fr")
    assert e.value.code == "bad_lang"
    with pytest.raises(StickError) as e:
        client.set_lang("fr")
    assert e.value.code == "bad_lang"
