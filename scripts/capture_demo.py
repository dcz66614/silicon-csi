"""Demo-capture helper for Silicon CSI.

Invokes make_demo to generate the demo screenshots and animated GIF
conforming to engineering blueprint sections 15.1 and 15.2.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure package is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from scripts.make_demo import make_demo
except ImportError:
    from make_demo import make_demo


def main() -> int:
    """Generate all demo assets."""
    print("Capturing Silicon CSI demo assets...")
    artifacts = make_demo()
    print(f"Successfully generated {len(artifacts)} demo artifacts:")
    for path in artifacts:
        print(f"  - {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
