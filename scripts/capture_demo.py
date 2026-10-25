"""Build the demo GIF and demo images from a real CASE-001 run.

The frames are demo images built from real run data. They are not Streamlit
captures. Playwright is not used.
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
    """Write assets/demo.gif and assets/demo_images from the real run."""
    print("Demo images built from real run data. Not Streamlit captures.")
    if _browser_capture_available():
        print("Playwright is installed. This script does not capture the Streamlit window.")
    artifacts = make_demo()
    print(f"Wrote {len(artifacts)} demo artifacts:")
    for path in artifacts:
        print(f"  - {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
