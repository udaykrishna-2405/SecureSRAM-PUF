"""End-to-end run of the Streamlit app on synthetic data (no hardware)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tools import make_synthetic

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture
def app(tmp_path, monkeypatch):
    make_synthetic.main(["--out", str(tmp_path / "synthetic"), "--powerups", "12"])
    monkeypatch.setenv("SRAM_PUF_HOME", str(tmp_path))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    at.toggle[0].set_value(True).run()  # "Use synthetic data"
    assert not at.exception
    return at


def _banner(at):
    return " ".join(m.value for m in at.markdown if "ACCEPT" in m.value or "REJECT" in m.value)


def test_real_mode_starts_empty_without_touching_serial(tmp_path, monkeypatch):
    monkeypatch.setenv("SRAM_PUF_HOME", str(tmp_path))
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert any("No power-ups saved" in i.value for i in at.info)


def test_full_synthetic_flow(app):
    at = app
    assert any(m.label == "Power-ups N" and m.value == "12" for m in at.metric)

    # Capture a new power-up and a simulated missed power-off.
    at.button(key="capture").click().run()
    assert not at.exception
    assert any("Saved" in s.value for s in at.success)
    at.checkbox[0].check().run()
    at.button(key="capture").click().run()
    assert any("Rejected" in w.value for w in at.warning)
    at.checkbox[0].uncheck().run()

    # Enroll then verify.
    at.button(key="enroll").click().run()
    assert not at.exception
    at.button(key="v_live").click().run()
    assert "✅ ACCEPT" in _banner(at)
    at.button(key="v_fake").click().run()
    assert "⛔ REJECT" in _banner(at)
    at.button(key="v_other").click().run()
    assert "⛔ REJECT" in _banner(at)
    assert not at.exception

    # Countdown timer starts and can be cancelled.
    at.button(key="cd_btn").click().run()
    assert not at.exception
    at.button(key="cd_cancel").click().run()
    assert not at.exception

    # Multi-device tab sees all five synthetic devices.
    assert any(m.label == "Devices compared" and m.value == "5" for m in at.metric)


def test_auth_log_records_attempts(app, tmp_path):
    from puf.storage import Storage
    at = app
    at.button(key="enroll").click().run()
    for key in ("v_live", "v_fake", "v_other"):
        at.button(key=key).click().run()
    log = Storage(tmp_path / "synthetic").auth_log()
    assert [r["result"] for r in reversed(log)] == ["ACCEPT", "REJECT", "REJECT"]
    assert all(45 < r["hd_pct"] < 55 for r in log if r["result"] == "REJECT")
