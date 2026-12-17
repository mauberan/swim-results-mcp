"""
pipeline.py: source -> JSON files -> PostgreSQL.

One competition at a time: fetch, parse, save as JSON, write to the database.
Competitions already saved are skipped, so after a stop run the same command again.
Run with --help for the options; each source adds its own.
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import time
from typing import Optional

import http_client
from config import COMPETITION_PAUSE
from http_client import RateLimited
from sources import DEFAULT_SOURCE, SOURCES, get_source
from sources.base import CompetitionRef, Source, check_document
from storage import (already_saved, build_registry, is_skipped, load_document,
                     mark_skipped, save_competition, saved_paths)
from utils.logging import setup_logging

log = logging.getLogger("pipeline")
DEFAULT_SEASONS_BACK = 5


def parse_seasons(text: Optional[str], source: Source) -> Optional[list[int]]:
    """None -> the last 5 seasons; 'all' -> None (every season); '2024-2026'; '2025,2027'.
    A season is named by the year it ends (2026 = 2025-26)."""
    if not text:
        end = source.season_of(dt.date.today().isoformat())
        return list(range(end - DEFAULT_SEASONS_BACK + 1, end + 1))
    if text.strip().lower() == "all":
        return None
    years: set[int] = set()
    for part in text.split(","):
        a, _, b = part.strip().partition("-")
        lo, hi = sorted((int(a), int(b or a)))
        years.update(range(lo, hi + 1))
    return sorted(years)


def select(source: Source, refs: list[CompetitionRef], ids: Optional[set[str]], since: Optional[int],
           force: bool, limit: Optional[int]) -> list[CompetitionRef]:
    if ids:
        refs = [r for r in refs if r.source_id in ids]
        missing = ids - {r.source_id for r in refs}
        if missing:
            log.warning(f"  not on the list: {sorted(missing)}")
    if since:
        refs = [r for r in refs if r.start_date and int(r.start_date[:4]) >= since]
    started = [r for r in refs if r.has_started()]
    if len(started) < len(refs):
        log.info(f"  {len(refs) - len(started)} competitions have not started yet: skipped")
    if not force:
        todo = [r for r in started if not already_saved(source.key, r.source_id)
                and not is_skipped(source.key, r.source_id)]
        log.info(f"  {len(started) - len(todo)} already saved or known empty: skipped (--force to redo)")
        started = todo
    return started[:limit] if limit else started


def run(source: Source, seasons: Optional[list[int]], ids: Optional[set[str]] = None,
        since: Optional[int] = None, limit: Optional[int] = None, force: bool = False,
        write_db: bool = True) -> None:
    log.info(f"{source.name}: seasons={seasons or 'all'} competitions={sorted(ids) if ids else 'all'} db={write_db}")
    if write_db:
        load_missing(source)
    todo = select(source, source.list_competitions(seasons), ids, since, force, limit)
    log.info(f"  {len(todo)} competitions to process")

    registry = build_registry()
    saved = written = empty = 0
    stopped = None
    try:
        for i, ref in enumerate(todo, 1):
            if i > 1 and http_client.STATS["requests"]:
                time.sleep(COMPETITION_PAUSE)
            log.info(f"[{i}/{len(todo)}] {ref.name}  id={ref.source_id}")
            try:
                raw = source.fetch(ref)
                doc = source.parse(ref, raw, registry) if raw is not None else None
            except RateLimited as e:
                stopped = e
                break
            except Exception as e:
                log.error(f"  failed: {e}", exc_info=True)
                continue
            if doc is None or not (doc.individual_scores or doc.relay_scores):
                log.warning("  no results: not saved")
                empty += 1
                if ref.is_final():
                    mark_skipped(source.key, ref.source_id, ref.name, "no results")
                continue
            log.info(f"  races={len(doc.races)} individual={len(doc.individual_scores)} "
                     f"relay={len(doc.relay_scores)} swimmers={len(doc.swimmers)}")
            problems = check_document(doc)
            if problems:
                log.warning(f"  {len(problems)} values break the rules in models.py, e.g. {problems[:3]}")
            save_competition(doc)
            saved += 1
            if write_db:
                written += _write(doc)
    finally:
        source.close()

    log.info(f"Done: {saved} saved, {written} written to the database, {empty} without results. "
             f"{http_client.STATS['requests']} requests, {http_client.STATS['cache_hits']} from cache")
    if stopped:
        log.error(f"STOPPED: the site is refusing requests ({stopped}). {len(todo) - i + 1} competitions left. "
                  "Wait at least an hour, then run the same command again. Slower: REQUEST_DELAY=5 ./scrape ...")
        raise SystemExit(2)


def _write(doc) -> bool:
    from db.document_writer import write_document
    try:
        write_document(doc)
        return True
    except Exception as e:
        log.error(f"  database write failed: {e}", exc_info=True)
        return False


def load_saved(source_key: Optional[str] = None, limit: Optional[int] = None) -> None:
    """Saved JSON -> database, without scraping."""
    paths = saved_paths(source_key)[:limit]
    n = 0
    for path in paths:
        log.info(f"  loading {path.parent.name}/{path.name}")
        n += _write(load_document(path))
    log.info(f"Done: {n}/{len(paths)} written to the database")


def load_missing(source: Source) -> None:
    """Competitions saved earlier with --no-db would be skipped as 'already saved':
    load the ones the database does not have."""
    from db.document_writer import competitions_in_db
    have = competitions_in_db(source.key)
    missing = [p for p in saved_paths(source.key) if p.stem not in have]
    if missing:
        log.info(f"  loading {len(missing)} saved competitions that are not in the database yet")
    for path in missing:
        _write(load_document(path))


def main() -> None:
    first = argparse.ArgumentParser(add_help=False)
    first.add_argument("--source", choices=list(SOURCES), default=None,
                       help=f"which results source (default {DEFAULT_SOURCE}; with --db-only: all)")
    known, _ = first.parse_known_args()
    source = get_source(known.source or DEFAULT_SOURCE)

    ap = argparse.ArgumentParser(parents=[first], description="Swimming results -> files and database")
    ap.add_argument("--competitions", help="comma list of the source's competition ids")
    ap.add_argument("--seasons", help="by end year: 2024-2026, or 2025,2027, or all (default: last 5 seasons)")
    ap.add_argument("--since", type=int, help="only competitions that start in this year or later")
    ap.add_argument("--limit", type=int, help="at most N competitions")
    ap.add_argument("--force", action="store_true", help="redo competitions already saved or known empty")
    ap.add_argument("--refresh", action="store_true", help="download again instead of using data/cache")
    ap.add_argument("--no-db", action="store_true", help="only write files")
    ap.add_argument("--db-only", action="store_true", help="only load saved files into the database")
    source.add_arguments(ap.add_argument_group(f"options of the source '{source.key}'"))
    args = ap.parse_args()
    try:
        source.configure(args)
        ids = {c.strip() for c in args.competitions.split(",") if c.strip()} if args.competitions else None
        seasons = parse_seasons(args.seasons or ("all" if ids else None), source)
    except ValueError as e:
        ap.error(str(e))

    setup_logging()
    http_client.REFRESH_CACHE = args.refresh
    try:
        if args.db_only:
            load_saved(args.source, args.limit)
        else:
            run(source, seasons, ids, args.since, args.limit, args.force, not args.no_db)
    finally:
        if not args.no_db:
            from db.connection import close_pool
            close_pool()


if __name__ == "__main__":
    main()
