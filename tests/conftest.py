"""pytest configuration for the repository-level test tier: setup only, no shared names.

Test modules import the scripts in ``tools/`` by name (``import catalog``), so ``tools/``
goes on ``sys.path`` before any test module is collected. Shared helpers live in
``helpers.py``; import them from there, never from ``conftest`` (``evals/`` has a
conftest too, and both suites run in one session).
"""

import sys
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parent.parent / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
