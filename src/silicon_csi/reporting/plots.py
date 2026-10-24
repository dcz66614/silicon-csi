"""Fixed-scale grid rendering and timeline contact sheets."""

from __future__ import annotations

import numpy as np
import plotly.graph_objects as go
from PIL import Image, ImageDraw

from silicon_csi.core.materials import (
    MATERIAL_COLORS,
    MATERIAL_NAMES,
    validate_material_codes,
)
from silicon_csi.core.simulator import SimulationResult
from silicon_csi.core.state import Snapshot

WATERMARK = "SIMULATED DATA / NOT A REAL MICROGRAPH"
DEFAULT_SCALE = 4
LABEL_HEIGHT = 18
FOOTER_HEIGHT = 20
BACKGROUND = (255, 255, 255)
TEXT_COLOUR = (24, 24, 24)
WATERMARK_COLOUR = (150, 24, 24)


def grid_to_rgb(grid: np.ndarray) -> np.ndarray:
    """Map material codes to the fixed palette without any auto-scaling."""

    validate_material_codes(grid)
    palette = np.asarray(MATERIAL_COLORS, dtype=np.uint8)
    return palette[grid]


def _text_width(draw: ImageDraw.ImageDraw, text: str) -> int:
    return int(draw.textbbox((0, 0), text)[2])


def render_grid(
    grid: np.ndarray,
    title: str = "",
    scale: int = DEFAULT_SCALE,
    footer_note: str | None = "simulation_units=cell",
) -> Image.Image:
    """Render one grid at a fixed scale and fixed full-grid coordinate range."""

    validate_material_codes(grid)
    if isinstance(scale, bool) or not isinstance(scale, int) or scale <= 0:
        raise ValueError("scale must be a positive integer")

    rgb = grid_to_rgb(grid)
    frame = Image.fromarray(rgb, mode="RGB").resize(
        (grid.shape[1] * scale, grid.shape[0] * scale),
        resample=Image.Resampling.NEAREST,
    )
    width = frame.width
    canvas = Image.new(
        "RGB",
        (width, LABEL_HEIGHT + frame.height + FOOTER_HEIGHT),
        BACKGROUND,
    )
    canvas.paste(frame, (0, LABEL_HEIGHT))
    draw = ImageDraw.Draw(canvas)

    if title:
        draw.text((4, 3), title, fill=TEXT_COLOUR)

    footer_y = LABEL_HEIGHT + frame.height + 3
    if footer_note:
        draw.text((4, footer_y), footer_note, fill=TEXT_COLOUR)
    watermark_width = _text_width(draw, WATERMARK)
    draw.text(
        (max(2, width - watermark_width - 4), footer_y),
        WATERMARK,
        fill=WATERMARK_COLOUR,
    )
    return canvas


def snapshot_title(snapshot: Snapshot, step_type: str | None = None) -> str:
    if snapshot.step_index == 0:
        return "INITIAL WORLD | step 0"
    suffix = f" ({step_type})" if step_type else ""
    return f"{snapshot.step_id}{suffix} | step {snapshot.step_index}"


def render_timeline(result: SimulationResult, scale: int = 2, columns: int = 3) -> Image.Image:
    """Render every snapshot as a fixed-scale contact sheet."""

    if isinstance(columns, bool) or not isinstance(columns, int) or columns <= 0:
        raise ValueError("columns must be a positive integer")
    if len(result.snapshots) == 0:
        raise ValueError("result has no snapshots")

    types = (None,) + tuple(result.step_types)
    tiles = [
        render_grid(
            snapshot.grid,
            title=snapshot_title(snapshot, types[index]),
            scale=scale,
            footer_note=None,
        )
        for index, snapshot in enumerate(result.snapshots)
    ]

    margin = 8
    tile_width = max(tile.width for tile in tiles)
    tile_height = max(tile.height for tile in tiles)
    rows = (len(tiles) + columns - 1) // columns
    sheet_width = columns * tile_width + (columns + 1) * margin
    sheet_height = rows * tile_height + (rows + 1) * margin

    sheet = Image.new("RGB", (sheet_width, sheet_height), BACKGROUND)
    for index, tile in enumerate(tiles):
        row, column = divmod(index, columns)
        x = margin + column * (tile_width + margin)
        y = margin + row * (tile_height + margin)
        sheet.paste(tile, (x, y))
    return sheet


def _material_colorscale() -> list[list[float | str]]:
    """Map each material code onto one band of the fixed palette."""

    count = len(MATERIAL_COLORS)
    scale: list[list[float | str]] = []
    for index, rgb in enumerate(MATERIAL_COLORS):
        color = f"rgb({rgb[0]},{rgb[1]},{rgb[2]})"
        scale.append([index / count, color])
        scale.append([(index + 1) / count, color])
    return scale


def plot_grid(grid: np.ndarray, title: str = "") -> go.Figure:
    """Draw one material grid. Every Streamlit view uses this figure.

    Row 0 stays at the top of the cross-section. Cells keep their material
    codes. The colour bar and the hover text both name the material.
    """

    values = np.array(grid, dtype=np.uint8, copy=True)
    validate_material_codes(values)
    height, width = values.shape
    names = np.asarray(MATERIAL_NAMES, dtype=object)[values]
    figure = go.Figure(
        data=go.Heatmap(
            z=values.astype(np.int16),
            x=list(range(width)),
            y=list(range(height)),
            customdata=names,
            colorscale=_material_colorscale(),
            zmin=-0.5,
            zmax=len(MATERIAL_NAMES) - 0.5,
            colorbar={
                "title": "material",
                "tickmode": "array",
                "tickvals": list(range(len(MATERIAL_NAMES))),
                "ticktext": list(MATERIAL_NAMES),
            },
            hovertemplate="x=%{x}<br>z=%{y}<br>material=%{customdata}<extra></extra>",
        )
    )
    figure.update_layout(
        title={"text": title, "x": 0, "xanchor": "left"} if title else None,
        height=560,
        margin={"l": 48, "r": 16, "t": 64, "b": 40},
        paper_bgcolor="white",
        plot_bgcolor="white",
        font={"color": "#083344"},
        xaxis={"title": "x", "constrain": "domain"},
        yaxis={
            "title": "z",
            "autorange": "reversed",
            "scaleanchor": "x",
            "scaleratio": 1,
        },
        annotations=[
            {
                "text": WATERMARK,
                "xref": "paper",
                "yref": "paper",
                "x": 1,
                "y": 1.08,
                "xanchor": "right",
                "yanchor": "bottom",
                "showarrow": False,
                "font": {"size": 10, "color": "rgb(150,24,24)"},
            }
        ],
    )
    return figure
