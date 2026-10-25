"""Build the demo GIF and screenshots.

A Streamlit screen capture needs a browser-automation library, and this
project does not depend on one. The frames are rendered from a real CASE-001
run: generate, diagnose, probe, replay, score, and the frozen TEST report.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from scripts.make_demo import make_demo
except ImportError:
    from make_demo import make_demo


def _browser_capture_available() -> bool:
    return importlib.util.find_spec("playwright") is not None


def main() -> int:
    """Write assets/demo.gif and assets/demo_images."""
    if _browser_capture_available():
        print("Playwright is installed, but this script renders the real run.")
    else:
        print("No Playwright install. Rendering frames from the CASE-001 run.")
    artifacts = make_demo()
    print(f"Wrote {len(artifacts)} demo artifacts:")
    for path in artifacts:
        print(f"  - {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
