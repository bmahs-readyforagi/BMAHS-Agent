from __future__ import annotations

import time

from bmahs.control import format_unix_ts, public_for_log, strip_secret


def test_strip_secret_drops_token() -> None:
    assert strip_secret({"ok": True, "token": "secret", "until": 100}) == {
        "ok": True,
        "until": 100,
    }


def test_format_unix_ts_readable() -> None:
    assert format_unix_ts(0) == 0
    assert format_unix_ts(-1) == 0
    stamp = 1_712_345_678
    text = format_unix_ts(stamp)
    assert isinstance(text, str)
    assert text == time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp))


def test_public_for_log_formats_until_and_ts() -> None:
    stamp = 1_788_497_814
    out = public_for_log(
        {
            "ok": True,
            "token": "secret-token",
            "holder": "bmahs-ctl",
            "until": stamp,
            "lease_sec": 7200,
            "ts": stamp,
            "nested": [{"until": stamp}],
        }
    )
    expected = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp))
    assert "token" not in out
    assert out["until"] == expected
    assert out["ts"] == expected
    assert out["lease_sec"] == 7200
    assert out["nested"][0]["until"] == expected
