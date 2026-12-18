"""Offline-first SQLite database for SMD markings, EIA-96 table, and scan history."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any, Optional

from utils.paths import components_db_path, resource_path

# Official EIA-96 1% 3-character resistor marking base values (codes 01..96)
EIA96_BASE_VALUES: tuple[int, ...] = (
    100, 102, 105, 107, 110, 113, 115, 118, 121, 124, 127, 130,
    133, 137, 140, 143, 147, 150, 154, 158, 162, 165, 169, 174,
    178, 182, 187, 191, 196, 200, 205, 210, 215, 221, 226, 232,
    237, 243, 249, 255, 261, 267, 274, 280, 287, 294, 301, 309,
    316, 324, 332, 340, 348, 357, 365, 374, 383, 392, 402, 412,
    422, 432, 442, 453, 464, 475, 487, 499, 511, 523, 536, 549,
    562, 576, 590, 604, 619, 634, 649, 665, 681, 698, 715, 732,
    750, 768, 787, 806, 825, 845, 866, 887, 909, 931, 953, 976,
)

EIA96_MULTIPLIERS: dict[str, float] = {
    "Z": 0.001,
    "Y": 0.01,
    "R": 0.01,
    "X": 0.1,
    "S": 0.1,
    "A": 1.0,
    "B": 10.0,
    "H": 10.0,
    "C": 100.0,
    "D": 1000.0,
    "E": 10000.0,
    "F": 100000.0,
}


def normalize_marking(code: str) -> str:
    """Normalize an SMD marking or part code for resilient lookup."""
    return re.sub(r"[^A-Z0-9]+", "", str(code or "").upper())


def format_ohms_si(value_ohm: float) -> str:
    """Format an ohm value cleanly into Ω / kΩ / MΩ."""
    if value_ohm >= 1_000_000.0:
        v = value_ohm / 1_000_000.0
        return f"{v:g} MΩ"
    if value_ohm >= 1_000.0:
        v = value_ohm / 1_000.0
        return f"{v:g} kΩ"
    if value_ohm < 1.0:
        return f"{value_ohm:g} Ω ({value_ohm * 1000.0:g} mΩ)"
    return f"{value_ohm:g} Ω"


class ComponentDatabase:
    """Thread-safe local SQLite store for ComponentLens markings, EIA-96, and scan logs."""

    def __init__(
        self,
        db_path: Path | None = None,
        seed_path: Path | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else components_db_path()
        self.seed_path = (
            Path(seed_path)
            if seed_path is not None
            else resource_path("data/seed_components.json")
        )
        self._lock = threading.RLock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def initialize_and_seed(self) -> dict[str, int]:
        """Create schema if missing and idempotently seed SMD markings & EIA-96 table."""
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS smd_markings (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        marking_code TEXT NOT NULL,
                        marking_norm TEXT NOT NULL,
                        part_number TEXT NOT NULL,
                        category TEXT NOT NULL,
                        package TEXT NOT NULL,
                        pinout_text TEXT DEFAULT '',
                        specs_json TEXT DEFAULT '{}',
                        equivalents TEXT DEFAULT '',
                        datasheet_url TEXT DEFAULT '',
                        source TEXT DEFAULT 'SEED',
                        UNIQUE(marking_norm, part_number, package)
                    );
                    CREATE INDEX IF NOT EXISTS idx_smd_marking_code
                        ON smd_markings(marking_code);
                    CREATE INDEX IF NOT EXISTS idx_smd_marking_norm
                        ON smd_markings(marking_norm);
                    CREATE INDEX IF NOT EXISTS idx_smd_part_number
                        ON smd_markings(part_number);

                    CREATE TABLE IF NOT EXISTS eia96_codes (
                        code TEXT PRIMARY KEY,
                        base_value REAL NOT NULL,
                        multiplier_code TEXT NOT NULL,
                        multiplier REAL NOT NULL,
                        value_ohm REAL NOT NULL,
                        formatted TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS scan_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp TEXT NOT NULL,
                        image_path TEXT DEFAULT '',
                        detected_code TEXT DEFAULT '',
                        matched_part_number TEXT DEFAULT '',
                        package TEXT DEFAULT '',
                        source TEXT NOT NULL,
                        confidence REAL DEFAULT 0.0,
                        temp_c REAL,
                        notes TEXT DEFAULT '',
                        payload_json TEXT DEFAULT '{}'
                    );
                    CREATE INDEX IF NOT EXISTS idx_scan_history_ts
                        ON scan_history(timestamp DESC);
                    """
                )

                self._seed_smd_markings(conn)
                self._seed_eia96(conn)
                conn.commit()
            self._initialized = True
            return self.stats()

    def _ensure_ready(self) -> None:
        if not self._initialized:
            self.initialize_and_seed()

    def _seed_smd_markings(self, conn: sqlite3.Connection) -> None:
        if not self.seed_path.exists():
            return
        try:
            items = json.loads(self.seed_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(items, list):
            return

        rows: list[tuple[str, str, str, str, str, str, str, str, str, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            code = str(item.get("marking_code", "")).strip()
            part = str(item.get("part_number", "")).strip()
            cat = str(item.get("category", "SMD Component")).strip()
            pkg = str(item.get("package", "Unknown")).strip()
            if not code or not part:
                continue
            specs = item.get("specs_json", {})
            if not isinstance(specs, str):
                specs = json.dumps(specs or {}, ensure_ascii=False)
            rows.append(
                (
                    code,
                    normalize_marking(code),
                    part,
                    cat,
                    pkg,
                    str(item.get("pinout_text", "")).strip(),
                    specs,
                    str(item.get("equivalents", "")).strip(),
                    str(item.get("datasheet_url", "")).strip(),
                    "SEED",
                )
            )
        if rows:
            conn.executemany(
                """
                INSERT OR IGNORE INTO smd_markings (
                    marking_code, marking_norm, part_number, category, package,
                    pinout_text, specs_json, equivalents, datasheet_url, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

    def _seed_eia96(self, conn: sqlite3.Connection) -> None:
        cur = conn.execute("SELECT COUNT(*) FROM eia96_codes")
        existing = int(cur.fetchone()[0])
        expected = len(EIA96_BASE_VALUES) * len(EIA96_MULTIPLIERS)
        if existing >= expected:
            return
        rows: list[tuple[str, float, str, float, float, str]] = []
        for idx, base in enumerate(EIA96_BASE_VALUES, start=1):
            num_str = f"{idx:02d}"
            for m_code, mult in EIA96_MULTIPLIERS.items():
                code = f"{num_str}{m_code}"
                val = round(base * mult, 6)
                rows.append((code, float(base), m_code, float(mult), val, format_ohms_si(val)))
        conn.executemany(
            """
            INSERT OR IGNORE INTO eia96_codes (
                code, base_value, multiplier_code, multiplier, value_ohm, formatted
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_specs = d.get("specs_json", "{}")
        if isinstance(raw_specs, str):
            try:
                d["specs"] = json.loads(raw_specs)
            except json.JSONDecodeError:
                d["specs"] = {}
        elif isinstance(raw_specs, dict):
            d["specs"] = raw_specs
        else:
            d["specs"] = {}
        return d

    def lookup_marking(
        self,
        code: str,
        package: Optional[str] = None,
        fuzzy_variants: Optional[list[str]] = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        """Lookup SMD marking or part number with exact, normalized, fuzzy, and package ranking."""
        self._ensure_ready()
        raw = str(code or "").strip()
        norm = normalize_marking(raw)
        if not raw and not norm:
            return []

        pkg_norm = normalize_marking(package or "")
        variants = [normalize_marking(v) for v in (fuzzy_variants or []) if normalize_marking(v)]
        variant_ranks = {v: i for i, v in enumerate(variants)}
        search_norms = list(dict.fromkeys(([norm] if norm else []) + variants))

        candidates: dict[int, dict[str, Any]] = {}
        with self._lock, self._connect() as conn:
            if search_norms:
                placeholders = ",".join("?" for _ in search_norms)
                rows = conn.execute(
                    f"""
                    SELECT * FROM smd_markings
                    WHERE marking_norm IN ({placeholders})
                       OR UPPER(marking_code) = ?
                    """,
                    [*search_norms, raw.upper()],
                ).fetchall()
                for r in rows:
                    candidates[int(r["id"])] = self._row_to_dict(r)

            # Part-number & prefix fallback if few exact/fuzzy hits
            if len(candidates) < limit and len(norm) >= 2:
                rows = conn.execute(
                    """
                    SELECT * FROM smd_markings
                    WHERE UPPER(REPLACE(REPLACE(part_number, '-', ''), ' ', '')) LIKE ?
                       OR marking_norm LIKE ?
                    LIMIT ?
                    """,
                    (f"%{norm}%", f"{norm}%", max(limit * 2, 20)),
                ).fetchall()
                for r in rows:
                    rid = int(r["id"])
                    if rid not in candidates:
                        candidates[rid] = self._row_to_dict(r)

        scored: list[tuple[float, dict[str, Any]]] = []
        for item in candidates.values():
            m_raw = str(item.get("marking_code", "")).upper()
            m_norm = str(item.get("marking_norm", ""))
            p_norm = normalize_marking(str(item.get("part_number", "")))
            i_pkg = normalize_marking(str(item.get("package", "")))

            if m_raw == raw.upper():
                score = 1.00
                match_kind = "EXACT"
            elif m_norm == norm:
                score = 0.96
                match_kind = "NORMALIZED"
            elif p_norm == norm:
                score = 0.94
                match_kind = "PART_EXACT"
            elif m_norm in variant_ranks:
                score = max(0.72, 0.90 - variant_ranks[m_norm] * 0.015)
                match_kind = "FUZZY"
            elif norm and (m_norm.startswith(norm) or norm in p_norm):
                score = 0.65
                match_kind = "PARTIAL"
            else:
                score = 0.50
                match_kind = "RELATED"

            if pkg_norm and i_pkg:
                if pkg_norm == i_pkg or pkg_norm in i_pkg or i_pkg in pkg_norm:
                    score += 0.12

            item["match_score"] = round(min(1.0, score), 3)
            item["match_kind"] = match_kind
            scored.append((score, item))

        scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("package", "")), str(pair[1].get("part_number", ""))))
        return [item for _, item in scored[:limit]]

    def upsert_marking(
        self,
        marking_code: str,
        part_number: str,
        category: str,
        package: str,
        pinout_text: str = "",
        specs: Optional[dict[str, Any]] = None,
        equivalents: str = "",
        datasheet_url: str = "",
        source: str = "AI_LEARNED",
    ) -> int:
        """Insert or update an SMD marking entry (supports self-learning database growth)."""
        self._ensure_ready()
        code = str(marking_code).strip()
        part = str(part_number).strip()
        pkg = str(package or "Unknown").strip()
        norm = normalize_marking(code) or normalize_marking(part)
        if not norm or not part:
            raise ValueError("marking_code ve part_number zorunludur.")
        specs_str = json.dumps(specs or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO smd_markings (
                    marking_code, marking_norm, part_number, category, package,
                    pinout_text, specs_json, equivalents, datasheet_url, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(marking_norm, part_number, package) DO UPDATE SET
                    category=excluded.category,
                    pinout_text=CASE WHEN excluded.pinout_text != '' THEN excluded.pinout_text ELSE smd_markings.pinout_text END,
                    specs_json=CASE WHEN excluded.specs_json != '{}' THEN excluded.specs_json ELSE smd_markings.specs_json END,
                    equivalents=CASE WHEN excluded.equivalents != '' THEN excluded.equivalents ELSE smd_markings.equivalents END,
                    datasheet_url=CASE WHEN excluded.datasheet_url != '' THEN excluded.datasheet_url ELSE smd_markings.datasheet_url END,
                    source=excluded.source
                """,
                (
                    code or part,
                    norm,
                    part,
                    str(category or "SMD Component").strip(),
                    pkg,
                    str(pinout_text or "").strip(),
                    specs_str,
                    str(equivalents or "").strip(),
                    str(datasheet_url or "").strip(),
                    str(source or "USER").strip(),
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id FROM smd_markings WHERE marking_norm=? AND part_number=? AND package=?",
                (norm, part, pkg),
            ).fetchone()
            return int(row["id"]) if row else 0

    def lookup_eia96(self, code: str) -> Optional[dict[str, Any]]:
        """Lookup a 3-char EIA-96 resistor code (e.g. '01C') in SQLite."""
        self._ensure_ready()
        clean = normalize_marking(code)
        if len(clean) != 3:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM eia96_codes WHERE code = ?", (clean,)).fetchone()
            return dict(row) if row else None

    def add_scan_history(
        self,
        detected_code: str,
        matched_part_number: str,
        source: str,
        image_path: str = "",
        package: str = "",
        confidence: float = 0.0,
        temp_c: Optional[float] = None,
        notes: str = "",
        payload: Optional[dict[str, Any]] = None,
    ) -> int:
        """Persist a component recognition scan event to scan_history."""
        self._ensure_ready()
        ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        payload_str = json.dumps(payload or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO scan_history (
                    timestamp, image_path, detected_code, matched_part_number,
                    package, source, confidence, temp_c, notes, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    str(image_path or ""),
                    str(detected_code or ""),
                    str(matched_part_number or ""),
                    str(package or ""),
                    str(source or "LOCAL_OCR"),
                    float(confidence or 0.0),
                    float(temp_c) if temp_c is not None else None,
                    str(notes or ""),
                    payload_str,
                ),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    def list_scan_history(self, limit: int = 50) -> list[dict[str, Any]]:
        self._ensure_ready()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scan_history ORDER BY id DESC LIMIT ?",
                (max(1, min(500, int(limit))),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["payload"] = json.loads(d.get("payload_json") or "{}")
            except json.JSONDecodeError:
                d["payload"] = {}
            out.append(d)
        return out

    def get_last_scan(self) -> Optional[dict[str, Any]]:
        rows = self.list_scan_history(limit=1)
        return rows[0] if rows else None

    def stats(self) -> dict[str, int]:
        self._ensure_ready()
        with self._lock, self._connect() as conn:
            m_cnt = int(conn.execute("SELECT COUNT(*) FROM smd_markings").fetchone()[0])
            e_cnt = int(conn.execute("SELECT COUNT(*) FROM eia96_codes").fetchone()[0])
            h_cnt = int(conn.execute("SELECT COUNT(*) FROM scan_history").fetchone()[0])
        return {"smd_markings": m_cnt, "eia96_codes": e_cnt, "scan_history": h_cnt}

    def list_distinct_categories(self) -> list[str]:
        self._ensure_ready()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT category FROM smd_markings WHERE category IS NOT NULL AND TRIM(category) != '' ORDER BY category"
            ).fetchall()
        return [str(r[0]).strip() for r in rows if str(r[0]).strip()]

    def list_distinct_packages(self) -> list[str]:
        self._ensure_ready()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT package FROM smd_markings WHERE package IS NOT NULL AND TRIM(package) != '' ORDER BY package"
            ).fetchall()
        return [str(r[0]).strip() for r in rows if str(r[0]).strip()]

    def find_existing_marking(self, marking_code: str, package: str = "") -> list[dict[str, Any]]:
        self._ensure_ready()
        norm = normalize_marking(marking_code)
        if not norm:
            return []
        pkg = str(package or "").strip()
        with self._lock, self._connect() as conn:
            if pkg:
                rows = conn.execute(
                    "SELECT * FROM smd_markings WHERE marking_norm = ? AND UPPER(package) = UPPER(?) ORDER BY id ASC",
                    (norm, pkg),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM smd_markings WHERE marking_norm = ? ORDER BY id ASC",
                    (norm,),
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def list_markings_for_clone(self, limit: int = 150) -> list[dict[str, Any]]:
        self._ensure_ready()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM smd_markings ORDER BY CASE WHEN source IN ('USER','AI_LEARNED') THEN 0 ELSE 1 END, marking_code ASC LIMIT ?",
                (max(1, min(600, int(limit))),),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]
