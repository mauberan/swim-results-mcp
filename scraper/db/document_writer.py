"""
Writes a CompetitionDocument to PostgreSQL in one transaction.

Order: source, competition, clubs, swimmers, events, heats, results. Safe to
repeat: the same document updates its rows instead of adding new ones.
"""
import json
import logging
from models import CompetitionDocument, Competition, Club, Swimmer, Race, IndividualScore, RelayScore
from db.connection import get_conn
from utils.time_utils import time_str_to_ms, is_non_time
from sources import get_source

log = logging.getLogger(__name__)


# =============================================================================
# Public interface
# =============================================================================

def write_document(doc: CompetitionDocument) -> None:
    """
    Writes a full CompetitionDocument to PostgreSQL in one transaction.
    Safe to call multiple times on the same document (idempotent).
    """
    with get_conn() as conn:
        club_id_map:    dict[int, int] = {}
        swimmer_id_map: dict[int, int] = {}
        event_id_map:   dict[int, int] = {}

        source = doc.competition.source
        _upsert_source(conn, source)
        comp_db_id = _upsert_competition(conn, doc.competition)

        for club in doc.clubs:
            club_id_map[club.id] = _upsert_club(conn, source, club)

        for swimmer in doc.swimmers:
            home_club_db_id = club_id_map.get(swimmer.club_id)
            swimmer_id_map[swimmer.id] = _upsert_swimmer(conn, source, swimmer, home_club_db_id)

        for race in doc.races:
            event_id_map[race.id] = _upsert_event(conn, comp_db_id, race)

        for score in doc.individual_scores:
            event_db_id   = event_id_map[score.race_id]
            swimmer_db_id = swimmer_id_map[score.swimmer_id]
            club_db_id    = club_id_map.get(score.club_id)
            _upsert_individual_score(conn, event_db_id, swimmer_db_id, club_db_id, score)

        for score in doc.relay_scores:
            event_db_id    = event_id_map[score.race_id]
            club_db_id     = club_id_map[score.club_id]
            swimmer_db_ids = [swimmer_id_map[sid] for sid in score.swimmer_ids]
            _upsert_relay_score(conn, event_db_id, club_db_id, swimmer_db_ids, score)

        log.info(
            f"  wrote: {len(doc.clubs)} clubs  {len(doc.swimmers)} swimmers  "
            f"{len(doc.races)} events  {len(doc.individual_scores)} results  "
            f"{len(doc.relay_scores)} relay results"
        )


# =============================================================================
# Private helpers
# =============================================================================

def _splits_to_jsonb(splits_str: str | None) -> str | None:
    """
    Convert the semicolon split string to a JSONB-compatible dict.

    Input:  "25.43;51.22;1:08.11"
    Output: '{"1": "25.43", "2": "51.22", "3": "1:08.11"}'
    """
    if not splits_str:
        return None
    parts = [s.strip() for s in splits_str.split(";") if s.strip()]
    return json.dumps({str(i + 1): t for i, t in enumerate(parts)}, ensure_ascii=False)


def competitions_in_db(source: str) -> set[str]:
    with get_conn() as conn:
        return {r[0] for r in conn.execute(
            "SELECT source_id FROM competitions WHERE source = %s", (source,)).fetchall()}


def _upsert_source(conn, key: str) -> None:
    s = get_source(key)
    conn.execute(
        """
        INSERT INTO sources (key, name, country, language, home_url, season_start_month, notes)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (key) DO UPDATE SET
            name = EXCLUDED.name, country = EXCLUDED.country, language = EXCLUDED.language,
            home_url = EXCLUDED.home_url, season_start_month = EXCLUDED.season_start_month,
            notes = EXCLUDED.notes
        """,
        (key, s.name, s.country, s.language, s.home_url, s.season_start_month, s.notes))


def _upsert_competition(conn, c: Competition) -> int:
    return conn.execute(
        """
        INSERT INTO competitions
            (source, source_id, results_ref, name, start_date, end_date, season, sport_type,
             discipline, pool_course, pool_course_source, league, league_source)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (source, source_id) DO UPDATE SET
            results_ref = EXCLUDED.results_ref,
            name        = EXCLUDED.name,
            start_date  = COALESCE(EXCLUDED.start_date, competitions.start_date),
            end_date    = COALESCE(EXCLUDED.end_date,   competitions.end_date),
            season      = COALESCE(EXCLUDED.season,     competitions.season),
            sport_type  = EXCLUDED.sport_type,
            discipline  = EXCLUDED.discipline,
            -- a course or league set by hand in the database (source 'manual') is kept
            pool_course = CASE WHEN competitions.pool_course_source = 'manual'
                               THEN competitions.pool_course ELSE EXCLUDED.pool_course END,
            pool_course_source = CASE WHEN competitions.pool_course_source = 'manual'
                               THEN 'manual' ELSE EXCLUDED.pool_course_source END,
            league = CASE WHEN competitions.league_source = 'manual'
                          THEN competitions.league ELSE EXCLUDED.league END,
            league_source = CASE WHEN competitions.league_source = 'manual'
                          THEN 'manual' ELSE EXCLUDED.league_source END
        RETURNING id
        """,
        (c.source, c.source_id, c.results_ref or None, c.name, c.start_date or None, c.end_date or None,
         c.season, c.sport_type or None, c.discipline, c.pool_course, c.pool_course_source,
         c.league, c.league_source)
    ).fetchone()[0]


def _upsert_club(conn, source: str, club: Club) -> int:
    return conn.execute(
        """
        INSERT INTO clubs (source, name) VALUES (%s, %s)
        ON CONFLICT (source, name) DO UPDATE SET name = EXCLUDED.name
        RETURNING id
        """,
        (source, club.name)
    ).fetchone()[0]


def _upsert_swimmer(conn, source: str, s: Swimmer, home_club_db_id: int | None) -> int:
    """By the source's own swimmer id when it has one, else by name + birth year."""
    target = "(source, source_id) WHERE source_id IS NOT NULL" if s.source_id \
        else "(source, full_name, birth_year) WHERE source_id IS NULL"
    return conn.execute(
        f"""
        INSERT INTO swimmers (source, source_id, full_name, birth_year, club_id, gender)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT {target} DO UPDATE SET
            full_name  = EXCLUDED.full_name,
            birth_year = COALESCE(EXCLUDED.birth_year, swimmers.birth_year),
            club_id    = COALESCE(EXCLUDED.club_id,    swimmers.club_id),
            gender     = COALESCE(EXCLUDED.gender,     swimmers.gender)
        RETURNING id
        """,
        (source, s.source_id or None, s.full_name, s.birth_year, home_club_db_id, s.gender)
    ).fetchone()[0]


def _upsert_event(conn, competition_db_id: int, race: Race) -> int:
    return conn.execute(
        """
        INSERT INTO events
            (competition_id, source_event_id, event_num, name,
             distance, stroke, gender, category,
             age_kind, age_min, age_max, birth_year_min, birth_year_max,
             is_relay, race_date, start_time)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (competition_id, source_event_id) DO UPDATE SET
            event_num  = EXCLUDED.event_num,
            name       = EXCLUDED.name,
            distance   = EXCLUDED.distance,
            stroke     = EXCLUDED.stroke,
            gender     = EXCLUDED.gender,
            category   = EXCLUDED.category,
            age_kind   = EXCLUDED.age_kind,
            age_min    = EXCLUDED.age_min,
            age_max    = EXCLUDED.age_max,
            birth_year_min = EXCLUDED.birth_year_min,
            birth_year_max = EXCLUDED.birth_year_max,
            is_relay   = EXCLUDED.is_relay,
            race_date  = EXCLUDED.race_date,
            start_time = EXCLUDED.start_time
        RETURNING id
        """,
        (competition_db_id, race.source_event_id, race.event_num,
         f"{'4x' if race.is_relay else ''}{race.distance} {race.stroke} {race.gender}",
         race.distance, race.stroke.lower(), race.gender, race.category,
         race.age_kind, race.age_min, race.age_max, race.birth_year_min, race.birth_year_max,
         race.is_relay, race.race_date or None, race.start_time)
    ).fetchone()[0]


def _get_or_create_heat(conn, event_db_id: int, heat_num: int) -> int:
    row = conn.execute(
        """
        INSERT INTO heats (event_id, heat_num)
        VALUES (%s, %s)
        ON CONFLICT (event_id, heat_num) DO UPDATE SET heat_num = EXCLUDED.heat_num
        RETURNING id
        """,
        (event_db_id, heat_num)
    ).fetchone()
    return row[0]


def _upsert_individual_score(
    conn, event_db_id: int, swimmer_db_id: int,
    club_db_id: int | None, score: IndividualScore,
) -> None:
    heat_db_id     = _get_or_create_heat(conn, event_db_id, score.heat_num)
    time_ms        = time_str_to_ms(score.result_time)
    is_dsq, is_dns = is_non_time(score.result_time)
    splits_json    = _splits_to_jsonb(score.splits)

    conn.execute(
        """
        INSERT INTO results
            (heat_id, swimmer_id, club_id, lane, time_ms, dsq, dns,
             place, points, team_points, reaction_time, splits)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (heat_id, swimmer_id) DO UPDATE SET
            club_id       = EXCLUDED.club_id,
            lane          = EXCLUDED.lane,
            time_ms       = EXCLUDED.time_ms,
            dsq           = EXCLUDED.dsq,
            dns           = EXCLUDED.dns,
            place         = EXCLUDED.place,
            points        = EXCLUDED.points,
            team_points   = EXCLUDED.team_points,
            reaction_time = EXCLUDED.reaction_time,
            splits        = EXCLUDED.splits
        """,
        (heat_db_id, swimmer_db_id, club_db_id, score.lane,
         time_ms, is_dsq, is_dns,
         score.place, score.points, score.team_points,
         score.reaction_time, splits_json)
    )


def _upsert_relay_score(
    conn, event_db_id: int, club_db_id: int,
    swimmer_db_ids: list[int], score: RelayScore,
) -> None:
    heat_db_id     = _get_or_create_heat(conn, event_db_id, score.heat_num)
    time_ms        = time_str_to_ms(score.result_time)
    is_dsq, is_dns = is_non_time(score.result_time)
    splits_json    = _splits_to_jsonb(score.splits)

    conn.execute(
        """
        INSERT INTO relay_results
            (heat_id, club_id, swimmer_ids, lane, time_ms, dsq, dns,
             place, points, team_points, splits)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (heat_id, club_id, lane) DO UPDATE SET
            swimmer_ids = EXCLUDED.swimmer_ids,
            time_ms     = EXCLUDED.time_ms,
            dsq         = EXCLUDED.dsq,
            dns         = EXCLUDED.dns,
            place       = EXCLUDED.place,
            points      = EXCLUDED.points,
            team_points = EXCLUDED.team_points,
            splits      = EXCLUDED.splits
        """,
        (heat_db_id, club_db_id, swimmer_db_ids, score.lane,
         time_ms, is_dsq, is_dns,
         score.place, score.points, score.team_points,
         splits_json)
    )
