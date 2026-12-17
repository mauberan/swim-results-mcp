"""storage.py: parsed competitions as files (JSON per competition, plus flat CSV tables)."""
from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Iterator, Optional

from config import CSV_DIR, JSON_DIR, SKIP_DIR
from models import CompetitionDocument, IdRegistry
from sources import get_source

log = logging.getLogger(__name__)

# CSV table -> IdRegistry entity
TABLES = {
    "competitions":      "competition",
    "races":             "race",
    "clubs":             "club",
    "swimmers":          "swimmer",
    "individual_scores": "individual_score",
    "relay_scores":      "relay_score",
}


def build_registry() -> IdRegistry:
    """Continues the ids after the ones already in the CSV files."""
    registry = IdRegistry()
    for table, entity in TABLES.items():
        path = CSV_DIR / f"{table}.csv"
        if path.exists():
            with path.open(encoding="utf-8-sig", newline="") as fh:
                registry.seed(entity, max((int(r["id"]) for r in csv.DictReader(fh)), default=0))
    return registry


def json_path(source: str, source_id: str) -> Path:
    return JSON_DIR / source / f"{source_id}.json"


def already_saved(source: str, source_id: str) -> bool:
    return json_path(source, source_id).exists()


def save_competition(doc: CompetitionDocument) -> None:
    path = json_path(doc.competition.source, doc.competition.source_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(doc.to_json(), encoding="utf-8")
    write_csvs(doc)


def saved_paths(source: Optional[str] = None) -> list[Path]:
    return sorted(JSON_DIR.glob(f"{source or '*'}/*.json"), key=lambda p: (p.parent.name, len(p.stem), p.stem))


def load_document(path: Path) -> CompetitionDocument:
    """A saved competition, with the source's current classification applied."""
    doc = CompetitionDocument.from_dict(json.loads(path.read_text(encoding="utf-8")))
    get_source(doc.competition.source).reclassify(doc)
    return doc


def load_all(source: Optional[str] = None) -> Iterator[CompetitionDocument]:
    for path in saved_paths(source):
        yield load_document(path)


def write_csvs(doc: CompetitionDocument) -> None:
    for table, rows in doc.to_flat_tables().items():
        if not rows:
            continue
        path = CSV_DIR / f"{table}.csv"
        new = not path.exists()
        with path.open("a", newline="", encoding="utf-8-sig" if new else "utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            if new:
                w.writeheader()
            w.writerows(rows)


# Finished competitions found without results are not requested again; --force retries them.
def mark_skipped(source: str, source_id: str, name: str, reason: str) -> None:
    path = SKIP_DIR / source / f"{source_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source_id": source_id, "name": name, "reason": reason},
                               ensure_ascii=False), encoding="utf-8")


def is_skipped(source: str, source_id: str) -> bool:
    return (SKIP_DIR / source / f"{source_id}.json").exists()
