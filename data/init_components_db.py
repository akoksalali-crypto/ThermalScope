"""Standalone initializer & seed runner for ComponentLens SQLite database."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.component_db import ComponentDatabase


def main() -> int:
    db = ComponentDatabase()
    stats = db.initialize_and_seed()
    print(
        f"ComponentLens DB initialized at {db.db_path} | "
        f"smd_markings={stats['smd_markings']}, "
        f"eia96_codes={stats['eia96_codes']}, "
        f"scan_history={stats['scan_history']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
