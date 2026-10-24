"""T19: Streamlit smoke test for the Home, timeline, and comparison pages."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _assert_clean(at: AppTest) -> None:
    problems = [f"{exc.value}\n{''.join(exc.stack_trace)}" for exc in at.exception]
    assert not problems, "\n".join(problems)


def _button(at: AppTest, label: str):
    matches = [button for button in at.button if button.label == label]
    assert matches, label
    return matches[0]


class TestUiSmoke:
    def test_app_and_each_page_run(self) -> None:
        at = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=60)
        at.run()
        _assert_clean(at)
        assert at.title[0].value == "Silicon CSI"
        assert at.warning

        _button(at, "Learn fabrication").click().run()
        _assert_clean(at)
        assert at.title[0].value == "Fabrication Timeline"
        step = next(radio for radio in at.radio if radio.label == "Process step")
        step.set_value(step.options[0]).run()
        _assert_clean(at)

        at.sidebar.radio[0].set_value("Target vs Observation").run()
        _assert_clean(at)
        assert at.title[0].value == "Target vs observation"

        at.sidebar.radio[0].set_value("Home").run()
        _assert_clean(at)
        assert at.title[0].value == "Silicon CSI"
        _button(at, "Start standard case").click().run()
        _assert_clean(at)
        assert at.title[0].value == "Target vs observation"

        at.sidebar.radio[0].set_value("Home").run()
        _assert_clean(at)
        _button(at, "Run benchmark").click().run()
        _assert_clean(at)
        assert at.info
