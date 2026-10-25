"""Generate the 90-second demo GIF and the demo images.

Section 15.2 of the engineering blueprint:

- 0-10s: Home, local offline workbench, CASE-001.
- 10-25s: Fabrication timeline, S00 through S07.
- 25-40s: Final structure beside the public observation. The fault stays hidden.
- 40-55s: Diagnosis. One real probe is executed and its reading is shown.
- 55-75s: Counterfactual replay of the top candidate.
- 75-90s: Scorer reveal, then the frozen TEST report.

Every ranking, probe reading, cost, credit balance, diagnosis, and revealed
truth is taken from this run. TEST figures and gate lines are taken from the
committed redacted summary ``docs/results/test_v2.json``.

The GIF and PNG files are demo images built from real run data. They are
not Streamlit captures.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.core.materials import MATERIAL_NAMES
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics.counterfactual import (
    hypothesis_from_mapping,
    replay_counterfactual,
)
from silicon_csi.diagnostics.infer import PublicObservations, diagnose
from silicon_csi.evaluation.benchmark import DEV_CATEGORIES, fault_for
from silicon_csi.evaluation.scorer import grade
from silicon_csi.reporting.plots import (
    MATERIAL_COLORS,
    WATERMARK,
    WATERMARK_COLOUR,
    grid_to_rgb,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ASSETS_DIR = PROJECT_ROOT / "assets"
DEMO_IMAGES_DIR = ASSETS_DIR / "demo_images"
GIF_PATH = ASSETS_DIR / "demo.gif"
TEST_REPORT_PATH = PROJECT_ROOT / "docs" / "results" / "test_v2.json"

# Blueprint section 11.4 runtime target. It is not a measured result.
RUNTIME_TARGET_S = 15.0

UI_BG = (14, 17, 23)
PANEL_BG = (22, 27, 34)
CARD_BG = (30, 36, 46)
TEXT_WHITE = (240, 246, 252)
TEXT_MUTED = (139, 148, 158)
ACCENT_BLUE = (88, 166, 255)
ACCENT_GREEN = (63, 185, 80)
ACCENT_RED = (248, 81, 73)
ACCENT_AMBER = (210, 153, 34)
BORDER_COLOR = (48, 54, 61)

WIDTH = 1000
HEIGHT = 650

# One cycle of the section 15.2 script, in milliseconds.
HOME_MS = 10_000
TIMELINE_MS = 15_000
COMPARE_MS = 15_000
DIAGNOSIS_MS = 15_000
COUNTERFACTUAL_MS = 20_000
REVEAL_MS = 15_000


def _load_font(size: int = 14, bold: bool = False) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a UI font, or the bitmap default when the file is missing."""
    regular = "C:\\Windows\\Fonts\\segoeui.ttf"
    strong = "C:\\Windows\\Fonts\\segoeuib.ttf"
    path = strong if bold else regular
    if Path(path).is_file():
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def _draw_lines(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    lines: list[str],
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    step: int = 18,
) -> int:
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += step
    return y


def _draw_base_frame(
    title: str, subtitle: str, active_tab: str
) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """Dark application frame shared by every slide."""
    canvas = Image.new("RGB", (WIDTH, HEIGHT), UI_BG)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([(0, 0), (220, HEIGHT)], fill=PANEL_BG, outline=BORDER_COLOR)

    font_brand = _load_font(18, bold=True)
    draw.text((18, 16), "SILICON CSI", font=font_brand, fill=TEXT_WHITE)
    font_sub = _load_font(11, bold=False)
    draw.text((18, 38), "Forensics Workbench", font=font_sub, fill=ACCENT_BLUE)

    tabs = [
        ("Home", "01. Case Entry"),
        ("Timeline", "02. Timeline S00-S07"),
        ("Compare", "03. Target vs Obs"),
        ("Investigation", "04. Diagnosis & Probe"),
        ("Counterfactual", "05. Replay & Repair"),
        ("Benchmarks", "06. Benchmark TEST"),
    ]
    font_tab = _load_font(12, bold=False)
    font_tab_b = _load_font(12, bold=True)
    y = 75
    for tab_name, tab_label in tabs:
        is_active = tab_name == active_tab
        if is_active:
            draw.rectangle([(10, y - 4), (210, y + 26)], fill=CARD_BG, outline=ACCENT_BLUE)
            draw.rectangle([(10, y - 4), (14, y + 26)], fill=ACCENT_BLUE)
        font_to_use = font_tab_b if is_active else font_tab
        text_color = ACCENT_BLUE if is_active else TEXT_MUTED
        draw.text((22, y + 2), tab_label, font=font_to_use, fill=text_color)
        y += 36

    draw.rectangle([(12, HEIGHT - 70), (208, HEIGHT - 18)], fill=CARD_BG, outline=BORDER_COLOR)
    draw.text((20, HEIGHT - 64), "Engine: simulate() sole entry", font=font_sub, fill=TEXT_MUTED)
    draw.text((20, HEIGHT - 48), "Local CPU-only - No LLM", font=font_sub, fill=ACCENT_GREEN)
    draw.text((20, HEIGHT - 32), "Truth Firewall: ACTIVE", font=font_sub, fill=ACCENT_BLUE)

    draw.text((240, 16), title, font=_load_font(18, bold=True), fill=TEXT_WHITE)
    draw.text((240, 42), subtitle, font=_load_font(12), fill=TEXT_MUTED)
    draw.line([(240, 68), (WIDTH - 20, 68)], fill=BORDER_COLOR, width=1)
    draw.rectangle([(220, HEIGHT - 26), (WIDTH, HEIGHT)], fill=PANEL_BG)
    draw.text((230, HEIGHT - 20), "OFFLINE VERIFIED", font=font_sub, fill=TEXT_MUTED)
    draw.text((WIDTH - 380, HEIGHT - 20), WATERMARK, font=font_sub, fill=WATERMARK_COLOUR)
    return canvas, draw


def _draw_material_legend(draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
    font = _load_font(11)
    for code, name in enumerate(MATERIAL_NAMES):
        color = MATERIAL_COLORS[code]
        draw.rectangle([(x, y + 2), (x + 12, y + 14)], fill=color, outline=(255, 255, 255))
        draw.text((x + 16, y), f"{code}:{name}", font=font, fill=TEXT_MUTED)
        x += 75


def _render_scaled_grid(grid: np.ndarray, scale: int = 3) -> Image.Image:
    rgb = grid_to_rgb(grid)
    img = Image.fromarray(rgb, mode="RGB")
    new_size = (grid.shape[1] * scale, grid.shape[0] * scale)
    return img.resize(new_size, resample=Image.Resampling.NEAREST)


def _short_step(step: Any) -> str:
    """One caption built from the recipe step, not from a written-in thickness."""
    data = step.model_dump()
    head = f"{data['id']}: {data['type']}"
    if "material" in data and "thickness" in data:
        return f"{head} {data['material']} {data['thickness']}"
    if "thickness" in data:
        return f"{head} {data['thickness']}"
    if data.get("open_intervals"):
        start, end = data["open_intervals"][0]
        return f"{head} {start}-{end}"
    if "depth" in data:
        return f"{head} depth {data['depth']}"
    if "stop_z" in data:
        return f"{head} stop_z {data['stop_z']}"
    if "substrate_z" in data:
        return f"{head} z {data['substrate_z']}"
    return head


def _nominal_opening_x(recipe: Any) -> int:
    """Left edge of the recipe's first PATTERN opening."""
    for step in recipe.steps:
        intervals = getattr(step, "open_intervals", None)
        if intervals:
            return int(intervals[0][0])
    raise ValueError("recipe has no PATTERN opening")


def _format_weight(value: float) -> str:
    return f"{float(value):.1%}"


def _format_loss(value: float) -> str:
    return f"{float(value):.3f}"


def _format_error(value: float) -> str:
    number = float(value)
    if number == 0.0:
        return "0"
    return f"{number:.6f}"


def _describe_candidate(candidate: Any) -> str:
    step = "none" if candidate.step_id is None else candidate.step_id
    parameters = json.dumps(dict(candidate.parameters), sort_keys=True)
    return f"{candidate.fault_type} {step} {parameters}"


def _describe_truth(truth: Any) -> str:
    if truth is None:
        return "H0 none {}"
    parameters = json.dumps(dict(truth.parameters), sort_keys=True)
    return f"{truth.fault_type} {truth.step_id} {parameters}"


def _shown_probe_value(value: Any) -> str:
    if isinstance(value, int):
        return str(value)
    if isinstance(value, tuple):
        return f"{len(value)} rows"
    return str(value)


def _runtime_text(milliseconds: float) -> str:
    if milliseconds < 1000.0:
        return f"{milliseconds:.3f} ms"
    return f"{milliseconds / 1000.0:.3f} s"


def _accuracy_text(block: dict[str, Any]) -> str:
    return (
        f"{block['rate']:.2f} ({block['hits']}/{block['n']}) "
        f"[{block['low']:.2f}, {block['high']:.2f}]"
    )


def _paired_text(report: dict[str, Any], method: str) -> str:
    if method == "Full":
        return "reference"
    block = report["paired"][f"Full_minus_{method}"]["Top1"]
    return f"{block['mean']:+.2f} [{block['low']:.2f}, {block['high']:.2f}]"


def _method_order(report: dict[str, Any]) -> list[str]:
    """Full, B1, and B0 when the report has them. The H0 null is not a row."""
    present = report["by_method"]
    return [name for name in ("Full", "B1", "B0") if name in present]


def _gate_lines(report: dict[str, Any]) -> list[str]:
    """Gate text from report.json. The 15 s figure is the section 11.4 target."""
    full = report["by_method"]["Full"]
    baseline = report["by_method"]["B0"]
    gates = report["gates"]
    mean_ms = float(full["Runtime"]["mean_elapsed_ms"])
    mean_s = mean_ms / 1000.0
    runtime_ok = mean_s < RUNTIME_TARGET_S
    return [
        (
            f"top1_at_least_0.65: {gates['top1_at_least_0.65']} "
            f"(Full Top1 {_accuracy_text(full['Top1'])})"
        ),
        (
            f"top3_at_least_0.80: {gates['top3_at_least_0.80']} "
            f"(Full Top3 {_accuracy_text(full['Top3'])})"
        ),
        (
            f"top1_above_random_baseline: {gates['top1_above_random_baseline']} "
            f"(Full {full['Top1']['rate']:.3f} vs B0 {baseline['Top1']['rate']:.3f})"
        ),
        (
            f"mean runtime {mean_s:.3f} s vs section 11.4 target {RUNTIME_TARGET_S:.0f} s: "
            f"{'inside' if runtime_ok else 'outside'}"
        ),
        f"go_no_go: {report['go_no_go']}",
    ]


def _failure_lines(report: dict[str, Any]) -> list[str]:
    """Miss counts from the redacted summary. It has no per-case truth."""

    if "full_top1_miss_count" in report:
        full_misses = int(report["full_top1_miss_count"])
    else:
        full_misses = len(report.get("full_top1_misses") or [])
    b1 = report["by_method"]["B1"]["Top1"]
    b1_misses = int(b1["n"]) - int(b1["hits"])
    return [
        f"Full top-1 misses listed in the report: {full_misses}",
        f"B1 top-1 misses in the report: {b1_misses}",
    ]


def _load_test_report() -> dict[str, Any]:
    if not TEST_REPORT_PATH.is_file():
        raise FileNotFoundError(f"missing TEST report: {TEST_REPORT_PATH}")
    report = json.loads(TEST_REPORT_PATH.read_text(encoding="utf-8"))
    if "by_method" not in report or "gates" not in report:
        raise ValueError("TEST report is missing by_method or gates")
    return report


def run_case_001(recipe: Any) -> dict[str, Any]:
    """Generate CASE-001, diagnose it, probe once, replay, and score it."""
    seed = 1
    category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
    fault = fault_for(seed, category, recipe)
    generated = generate_case(recipe, "CASE-001", seed, fault)
    public = generated.bundle.public_case
    service = generated.observations
    nominal = simulate(recipe)

    before_obs = PublicObservations(image=service.image, records=service.observations)
    before = diagnose(public, before_obs, recipe=recipe)

    suggestion = before.suggested_next_check
    if suggestion is not None:
        record = service.request_probe(suggestion.probe, suggestion.x, suggestion.z)
        automatic = True
    else:
        record = service.request_probe("HEIGHT_PROBE", _nominal_opening_x(recipe))
        automatic = False

    after_obs = PublicObservations(image=service.image, records=service.observations)
    after = diagnose(public, after_obs, recipe=recipe)
    top = after.top_candidates[0]
    hypothesis = hypothesis_from_mapping(
        {
            "fault_type": top.fault_type,
            "step_id": top.step_id,
            "parameters": dict(top.parameters),
        }
    )
    counterfactual = replay_counterfactual(
        public, hypothesis, observations=after_obs, recipe=recipe
    )
    graded = grade(after, generated.bundle.private_truth)
    truth = generated.bundle.private_truth.true_hypothesis
    return {
        "nominal": nominal,
        "public": public,
        "image": service.image,
        "before": before,
        "after": after,
        "probe": {
            "probe": record.probe,
            "x": record.x,
            "z": record.z,
            "value": _shown_probe_value(record.value),
            "cost": record.cost,
            "remaining": service.remaining_budget,
            "automatic": automatic,
            "ambiguous_before": before.ambiguous,
        },
        "counterfactual": counterfactual,
        "grade": graded,
        "submitted_text": _describe_candidate(top),
        "truth_text": _describe_truth(truth),
    }


def build_slide_home(run: dict[str, Any]) -> Image.Image:
    public = run["public"]
    canvas, draw = _draw_base_frame(
        "Home / Case Selection",
        "Local offline workbench. CASE-001 is the case this demo runs.",
        "Home",
    )
    font_bold = _load_font(13, bold=True)
    font_body = _load_font(12)
    draw.rectangle([(240, 80), (WIDTH - 20, 150)], fill=CARD_BG, outline=BORDER_COLOR)
    draw.text((255, 90), "Virtual semiconductor failure forensics", font=font_bold, fill=TEXT_WHITE)
    draw.text(
        (255, 114),
        "Pure local simulation. No fabrication hardware. No large-model inference.",
        font=font_body,
        fill=TEXT_MUTED,
    )
    draw.rectangle([(240, 166), (WIDTH - 20, 330)], fill=CARD_BG, outline=ACCENT_BLUE)
    lines = [
        f"Selected case: {public.case_id}",
        f"Recipe: {public.recipe_id}",
        f"Grid: {public.simulation.width} x {public.simulation.height}",
        f"Inspection budget: {public.inspection_budget}",
        f"Allowed probes: {', '.join(public.allowed_probes)}",
        f"Public image: {run['image'].shape[0]} x {run['image'].shape[1]}",
    ]
    _draw_lines(draw, 255, 180, lines, font_body, TEXT_WHITE, step=22)
    return canvas


def build_slide_timeline(run: dict[str, Any], recipe: Any) -> Image.Image:
    result = run["nominal"]
    canvas, draw = _draw_base_frame(
        "Fabrication Timeline",
        "Nominal recipe snapshots from simulate().",
        "Timeline",
    )
    font_bold = _load_font(11, bold=True)
    snapshots = result.snapshots[1:]
    if len(snapshots) != len(recipe.steps):
        raise ValueError("snapshot count does not match the recipe steps")
    col_w = 175
    row_h = 150
    for idx, (step, snapshot) in enumerate(zip(recipe.steps, snapshots, strict=True)):
        column = idx % 4
        row = idx // 4
        px = 240 + column * (col_w + 12)
        py = 80 + row * (row_h + 10)
        draw.rectangle([(px, py), (px + col_w, py + row_h)], fill=CARD_BG, outline=BORDER_COLOR)
        draw.text((px + 6, py + 4), _short_step(step), font=font_bold, fill=ACCENT_BLUE)
        mini = _render_scaled_grid(snapshot.grid, scale=1).resize((col_w - 12, row_h - 28))
        canvas.paste(mini, (px + 6, py + 22))
    simulation = recipe.simulation
    footer = (
        f"Grid {simulation.width}x{simulation.height}, "
        f"substrate_start_z {simulation.substrate_start_z}."
    )
    draw.text((240, HEIGHT - 48), footer, font=_load_font(11), fill=TEXT_MUTED)
    return canvas


def build_timeline_step(run: dict[str, Any], recipe: Any, index: int) -> Image.Image:
    """One playback frame for a single nominal step."""
    result = run["nominal"]
    step = recipe.steps[index]
    snapshot = result.snapshots[index + 1]
    canvas, draw = _draw_base_frame(
        f"Fabrication Timeline  {index + 1}/{len(recipe.steps)}",
        _short_step(step),
        "Timeline",
    )
    image = _render_scaled_grid(snapshot.grid, scale=4)
    image = image.resize((520, 390))
    canvas.paste(image, (250, 90))
    _draw_material_legend(draw, 250, HEIGHT - 70)
    return canvas


def build_slide_compare(run: dict[str, Any]) -> Image.Image:
    nominal = run["nominal"].final_grid
    observed = run["image"]
    profile = run["public"].observation_profile
    canvas, draw = _draw_base_frame(
        "Target vs Public Observation",
        "The hidden fault is not shown on this page.",
        "Compare",
    )
    font_bold = _load_font(13, bold=True)
    font_body = _load_font(11)
    panel_w = 345
    panel_h = 300
    draw.rectangle([(240, 80), (240 + panel_w, 80 + panel_h)], fill=CARD_BG, outline=BORDER_COLOR)
    draw.text((255, 90), "Nominal final grid", font=font_bold, fill=ACCENT_GREEN)
    draw.text(
        (255, 110),
        f"shape {nominal.shape[0]} x {nominal.shape[1]}",
        font=font_body,
        fill=TEXT_MUTED,
    )
    target = _render_scaled_grid(nominal, scale=2).resize((panel_w - 20, panel_h - 60))
    canvas.paste(target, (250, 130))

    draw.rectangle([(615, 80), (615 + panel_w, 80 + panel_h)], fill=CARD_BG, outline=ACCENT_RED)
    draw.text((630, 90), "Public observation", font=font_bold, fill=ACCENT_RED)
    draw.text(
        (630, 110),
        f"shape {observed.shape[0]} x {observed.shape[1]}",
        font=font_body,
        fill=TEXT_MUTED,
    )
    obs = _render_scaled_grid(observed, scale=2).resize((panel_w - 20, panel_h - 60))
    canvas.paste(obs, (625, 130))

    lines = [
        f"label_flip_probability {profile.label_flip_probability}",
        f"height_sigma {profile.height_sigma}",
        "Fault type, step, and parameters stay hidden until submit.",
    ]
    _draw_lines(draw, 255, 400, lines, font_body, TEXT_WHITE, step=20)
    _draw_material_legend(draw, 255, HEIGHT - 70)
    return canvas


def build_slide_diagnosis(run: dict[str, Any]) -> Image.Image:
    before = run["before"]
    after = run["after"]
    probe = run["probe"]
    canvas, draw = _draw_base_frame(
        "Investigation: Diagnosis and Probe",
        "Ranking from diagnose(). The probe reading is from ObservationService.",
        "Investigation",
    )
    font_bold = _load_font(12, bold=True)
    font_body = _load_font(11)
    draw.text((240, 78), "Ranked candidates before the probe:", font=font_bold, fill=TEXT_WHITE)
    headers = [(250, "RANK"), (310, "CANDIDATE"), (620, "LOSS"), (720, "WEIGHT")]
    table_y = 100
    draw.rectangle([(240, table_y), (WIDTH - 20, table_y + 22)], fill=PANEL_BG)
    for x, label in headers:
        draw.text((x, table_y + 4), label, font=font_bold, fill=TEXT_MUTED)
    for index, candidate in enumerate(before.top_candidates[:3]):
        row_y = table_y + 26 + index * 28
        fill = CARD_BG if index == 0 else PANEL_BG
        outline = ACCENT_BLUE if index == 0 else None
        draw.rectangle([(240, row_y), (WIDTH - 20, row_y + 26)], fill=fill, outline=outline)
        color = ACCENT_BLUE if index == 0 else TEXT_WHITE
        draw.text((250, row_y + 5), f"#{candidate.rank}", font=font_bold, fill=color)
        draw.text((310, row_y + 5), _describe_candidate(candidate), font=font_body, fill=color)
        draw.text((620, row_y + 5), _format_loss(candidate.loss), font=font_body, fill=TEXT_WHITE)
        draw.text(
            (720, row_y + 5),
            _format_weight(candidate.relative_weight),
            font=font_bold,
            fill=ACCENT_GREEN if index == 0 else TEXT_MUTED,
        )

    if probe["automatic"]:
        choice_lines = ["Diagnoser suggested this probe."]
    else:
        choice_lines = [
            "Ranking is not ambiguous. Diagnoser suggested no probe.",
            "Measured a height at the recipe PATTERN opening.",
        ]
    lines = [
        f"ambiguous before probe: {probe['ambiguous_before']}",
        *choice_lines,
        (
            f"{probe['probe']} x={probe['x']} z={probe['z']} "
            f"value={probe['value']} cost={probe['cost']} remaining={probe['remaining']}"
        ),
        (
            f"Top weight before {_format_weight(before.top_candidates[0].relative_weight)} "
            f"after {_format_weight(after.top_candidates[0].relative_weight)}"
        ),
        (
            f"Top loss after probe {_format_loss(after.top_candidates[0].loss)} "
            f"ambiguous {after.ambiguous}"
        ),
        "Relative weight is an uncalibrated model weight.",
    ]
    _draw_lines(draw, 255, 230, lines, font_body, TEXT_WHITE, step=20)
    return canvas


def build_slide_counterfactual(run: dict[str, Any]) -> Image.Image:
    report = run["counterfactual"]
    observed = run["image"]
    canvas, draw = _draw_base_frame(
        "Counterfactual Replay",
        "Top candidate after the probe, replayed by simulate().",
        "Counterfactual",
    )
    font_bold = _load_font(11, bold=True)
    panels = [
        ("Observed", observed, ACCENT_RED),
        ("Fault world", report.candidate_fault_world.final_grid, ACCENT_AMBER),
        ("Repaired world", report.candidate_repaired_world.final_grid, ACCENT_GREEN),
        ("Nominal target", report.design_target.final_grid, ACCENT_BLUE),
    ]
    panel_w = 175
    panel_h = 250
    for index, (name, grid, color) in enumerate(panels):
        px = 240 + index * (panel_w + 12)
        draw.rectangle([(px, 80), (px + panel_w, 80 + panel_h)], fill=CARD_BG, outline=BORDER_COLOR)
        draw.text((px + 6, 86), name, font=font_bold, fill=color)
        image = _render_scaled_grid(grid, scale=1).resize((panel_w - 12, panel_h - 36))
        canvas.paste(image, (px + 6, 106))

    top = run["after"].top_candidates[0]
    lines = [
        f"Hypothesis: {_describe_candidate(top)}",
        f"Fit loss {_format_loss(report.hypothesis_fit_loss)}",
        f"Nominal fit loss {_format_loss(report.nominal_fit_loss)}",
        (
            f"Target error before {_format_error(report.repair_target_error_before)} "
            f"({report.defect_cells_before} cells)"
        ),
        (
            f"Target error after {_format_error(report.repair_target_error_after)} "
            f"({report.defect_cells_after} cells)"
        ),
        f"delta_error {_format_error(report.delta_error)}",
        f"root_cause_supported {report.root_cause_supported}",
    ]
    _draw_lines(draw, 255, 345, lines, _load_font(11), TEXT_WHITE, step=18)
    return canvas


def build_slide_benchmark(run: dict[str, Any], report: dict[str, Any]) -> Image.Image:
    canvas, draw = _draw_base_frame(
        "Reveal and TEST Benchmark",
        "Reveal is the scorer grade. The table is report.json.",
        "Benchmarks",
    )
    font_bold = _load_font(12, bold=True)
    font_body = _load_font(11)
    graded = run["grade"]
    draw.rectangle([(240, 78), (WIDTH - 20, 148)], fill=CARD_BG, outline=ACCENT_GREEN)
    reveal = [
        f"Submitted: {run['submitted_text']}",
        f"Revealed truth: {run['truth_text']}",
        f"Scorer top1_hit {graded.top1_hit} top3_hit {graded.top3_hit} status {graded.status}",
    ]
    _draw_lines(draw, 255, 86, reveal, font_body, TEXT_WHITE, step=18)

    seeds = report.get("config_seeds") or {}
    draw.text(
        (240, 158),
        f"TEST n={report['n_total']} seeds {seeds.get('start')}-{seeds.get('end')}",
        font=font_bold,
        fill=TEXT_WHITE,
    )
    table_y = 180
    draw.rectangle([(240, table_y), (WIDTH - 20, table_y + 20)], fill=PANEL_BG)
    for x, label in (
        (250, "METHOD"),
        (340, "TOP-1"),
        (560, "TOP-3"),
        (760, "RUNTIME"),
        (860, "FULL-THIS"),
    ):
        draw.text((x, table_y + 3), label, font=font_bold, fill=TEXT_MUTED)
    for index, name in enumerate(_method_order(report)):
        block = report["by_method"][name]
        row_y = table_y + 24 + index * 24
        fill = CARD_BG if name == "Full" else PANEL_BG
        draw.rectangle([(240, row_y), (WIDTH - 20, row_y + 22)], fill=fill)
        color = ACCENT_BLUE if name == "Full" else TEXT_WHITE
        draw.text((250, row_y + 3), name, font=font_bold, fill=color)
        draw.text((340, row_y + 3), _accuracy_text(block["Top1"]), font=font_body, fill=TEXT_WHITE)
        draw.text((560, row_y + 3), _accuracy_text(block["Top3"]), font=font_body, fill=TEXT_WHITE)
        runtime = _runtime_text(float(block["Runtime"]["mean_elapsed_ms"]))
        draw.text((760, row_y + 3), runtime, font=font_body, fill=TEXT_MUTED)
        draw.text((860, row_y + 3), _paired_text(report, name), font=font_body, fill=TEXT_WHITE)

    y = table_y + 24 + 3 * 24 + 8
    y = _draw_lines(draw, 250, y, _gate_lines(report), font_body, TEXT_WHITE, step=16)
    _draw_lines(draw, 250, y + 4, _failure_lines(report), font_body, ACCENT_AMBER, step=16)
    return canvas


def _gif_frames(
    run: dict[str, Any],
    recipe: Any,
    stills: dict[str, Image.Image],
) -> tuple[list[Image.Image], list[int]]:
    """Frames and per-frame durations that add up to the 90-second script.

    GIF delays are stored in centiseconds, so each duration is a multiple of 10 ms.
    """
    frames = [stills["01_home_screen.png"]]
    durations = [HOME_MS]
    step_count = len(recipe.steps)
    step_ms = (TIMELINE_MS // step_count // 10) * 10
    extra = TIMELINE_MS - step_ms * step_count
    for index in range(step_count):
        frames.append(build_timeline_step(run, recipe, index))
        durations.append(step_ms + (extra if index == step_count - 1 else 0))
    frames.extend(
        [
            stills["03_target_vs_observation.png"],
            stills["04_diagnosis_and_probe.png"],
            stills["05_counterfactual_replay.png"],
            stills["06_benchmarks_and_reveal.png"],
        ]
    )
    durations.extend([COMPARE_MS, DIAGNOSIS_MS, COUNTERFACTUAL_MS, REVEAL_MS])
    expected = HOME_MS + TIMELINE_MS + COMPARE_MS + DIAGNOSIS_MS + COUNTERFACTUAL_MS + REVEAL_MS
    if sum(durations) != expected or any(item % 10 != 0 for item in durations):
        raise RuntimeError("demo frame durations do not add up to 90 seconds")
    return frames, durations


def make_demo() -> list[Path]:
    """Run CASE-001 and write assets/demo_images plus assets/demo.gif."""
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    DEMO_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    recipe = load_recipe(PROJECT_ROOT / "recipes" / "via_basic_v1.json")
    print("Running CASE-001: generate, diagnose, probe, replay, score...")
    run = run_case_001(recipe)
    test_report = _load_test_report()

    stills = {
        "01_home_screen.png": build_slide_home(run),
        "02_fabrication_timeline.png": build_slide_timeline(run, recipe),
        "03_target_vs_observation.png": build_slide_compare(run),
        "04_diagnosis_and_probe.png": build_slide_diagnosis(run),
        "05_counterfactual_replay.png": build_slide_counterfactual(run),
        "06_benchmarks_and_reveal.png": build_slide_benchmark(run, test_report),
    }
    saved: list[Path] = []
    for name, image in stills.items():
        path = DEMO_IMAGES_DIR / name
        image.save(path)
        saved.append(path)
        print(f"Saved demo image built from real run data: {path}")

    frames, durations = _gif_frames(run, recipe, stills)
    frames[0].save(
        GIF_PATH,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
    )
    cycle_s = sum(durations) / 1000.0
    saved.append(GIF_PATH)
    probe = run["probe"]
    before = run["before"]
    print(
        "CASE-001 probe "
        f"{probe['probe']} x={probe['x']} value={probe['value']} "
        f"cost={probe['cost']} remaining={probe['remaining']} "
        f"automatic={probe['automatic']}"
    )
    for candidate in before.top_candidates:
        print(
            f"  rank {candidate.rank} {_describe_candidate(candidate)} "
            f"loss={_format_loss(candidate.loss)} "
            f"weight={_format_weight(candidate.relative_weight)}"
        )
    print("After the probe:")
    for candidate in run["after"].top_candidates:
        print(
            f"  rank {candidate.rank} {_describe_candidate(candidate)} "
            f"loss={_format_loss(candidate.loss)} "
            f"weight={_format_weight(candidate.relative_weight)}"
        )
    report = run["counterfactual"]
    print(
        "Counterfactual "
        f"fit={_format_loss(report.hypothesis_fit_loss)} "
        f"nominal={_format_loss(report.nominal_fit_loss)} "
        f"before={_format_error(report.repair_target_error_before)} "
        f"cells_before={report.defect_cells_before} "
        f"after={_format_error(report.repair_target_error_after)} "
        f"cells_after={report.defect_cells_after} "
        f"delta={_format_error(report.delta_error)} "
        f"supported={report.root_cause_supported}"
    )
    print(f"Submitted {run['submitted_text']}")
    print(
        f"Revealed {run['truth_text']} "
        f"top1_hit={run['grade'].top1_hit} top3_hit={run['grade'].top3_hit}"
    )
    print(f"Saved GIF: {GIF_PATH} cycle={cycle_s:.1f}s bytes={GIF_PATH.stat().st_size}")
    return saved


if __name__ == "__main__":
    make_demo()
