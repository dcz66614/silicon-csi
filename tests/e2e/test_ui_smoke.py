"""T19/T20: Streamlit smoke tests for the workbench pages."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from streamlit.testing.v1 import AppTest

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.storage import save_case
from silicon_csi.evaluation.benchmark import DEV_CATEGORIES, fault_for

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

    def test_investigation_probe_submit_and_reveal(self) -> None:
        recipe = load_recipe(PROJECT_ROOT / "recipes" / "via_basic_v1.json")
        seed = 1
        fault = fault_for(seed, DEV_CATEGORIES[seed % len(DEV_CATEGORIES)], recipe)
        assert fault is not None
        case_id = f"DEV-{seed:03d}"
        temp = os.environ["TEMP"]
        with tempfile.TemporaryDirectory(dir=temp, prefix="silicon-csi-t20-") as directory:
            root = Path(directory)
            recipes = root / "recipes"
            recipes.mkdir()
            shutil.copy(
                PROJECT_ROOT / "recipes" / "via_basic_v1.json", recipes / "via_basic_v1.json"
            )
            generated = generate_case(recipe, case_id, seed, fault)
            save_case(generated.bundle, generated.observations, base=root)

            at = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=120)
            at.session_state["workspace_root"] = str(root)
            at.run()
            _assert_clean(at)
            at.sidebar.radio[0].set_value("Investigation").run()
            _assert_clean(at)
            assert at.title[0].value == "Investigation"
            assert any(box.value == case_id for box in at.selectbox)

            _button(at, "Request inspection").click().run()
            _assert_clean(at)
            assert "True fault:" not in _visible_text(at)

            _button(at, "Submit conclusion").click().run()
            _assert_clean(at)
            text = _visible_text(at)
            assert "True fault:" in text
            assert f"True fault: {fault.fault_type}" in text
            assert f"Location: {fault.step_id}" in text
            assert "Inspections used:" in text
            assert "Result:" in text


def _visible_text(at: AppTest) -> str:
    chunks: list[str] = []
    for name in ("markdown", "header", "subheader", "caption", "success", "info", "text", "title"):
        block = getattr(at, name)
        for item in block:
            chunks.append(str(item.value))
    return "\n".join(chunks)
