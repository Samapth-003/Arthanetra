"""Write a synthetic sample report, for trying the app without internet.

Usage: python scripts/make_sample.py          (writes sample-report.pdf)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.factory import build, standard  # noqa: E402

report = standard(notes=[(
    "Liquidity risk",
    "Management monitors liquidity risk every week. The sample company keeps cash and short-term deposits "
    "that cover at least three months of payments. This paragraph is invented for testing.")])
target = Path(sys.argv[1] if len(sys.argv) > 1 else "sample-report.pdf")
target.write_bytes(build(report))
print(f"Wrote {target}. It is synthetic data, not a real report.")
