"""
server.py: MCP server over swimming competition results.

Tools read the v_* views (db/002_views.sql) as the read-only `mcp_reader` login.
Typed tools first; `query_sql` is the escape hatch for questions no tool covers.

  python server.py                      Streamable HTTP on 0.0.0.0:8000/mcp (default, used in Docker)
  MCP_TRANSPORT=stdio python server.py  stdio, for clients that start the server themselves
"""
from __future__ import annotations

import os
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from mcp.server.mcpserver.exceptions import ToolError

import db

INSTRUCTIONS = """\
Swimming competition results: individual and relay races, swimmers, clubs, rankings.
Start with data_status: it lists the sources (federations or leagues) that are loaded, the
language of their names, and notes on their leagues and categories. Search names in that language.
Then use search_swimmers / search_clubs / list_competitions to find ids. Ids are this database's own.
Times are given as text ("1:05.43") and as time_ms. pool_course is SC (25 m), LC (50 m) or
SCY (25 yards), null when unknown; never compare times across courses without saying so.
distance is in metres, or yards for SCY. A season is named by the year it ends (2026 = 2025-26).
Use query_sql (read-only, v_* views only) only when no other tool fits; read swim://schema first.
The results are about real people, many of them children: answer the question asked and
don't compile personal profiles beyond sport results.
"""

mcp = MCPServer(name="swim-results", title="Swimming results", instructions=INSTRUCTIONS, version="0.1.0")
RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def _where(conds: list[str]) -> str:
    return ("WHERE " + " AND ".join(conds)) if conds else ""


# ── overview ─────────────────────────────────────────────────────

@mcp.tool(annotations=RO)
def data_status() -> dict:
    """What the database holds: sources (with language and notes), seasons, disciplines, leagues,
    counts and the latest competition. Call this first."""
    totals = db.one("""
        SELECT (SELECT count(*) FROM v_competitions) AS competitions,
               (SELECT count(*) FROM v_swims)        AS individual_results,
               (SELECT count(*) FROM v_relays)       AS relay_results,
               (SELECT count(*) FROM v_swimmers)     AS swimmers,
               (SELECT count(*) FROM v_clubs)        AS clubs""")
    by = db.rows("""
        SELECT source, season, discipline, league, count(*) AS competitions,
               sum(individual_results)::int AS individual_results, sum(relay_results)::int AS relay_results
        FROM v_competitions GROUP BY 1, 2, 3, 4 ORDER BY 1, 2 DESC NULLS LAST, 3, 4""")
    latest = db.one("SELECT competition_id, source, name, start_date, discipline, league FROM v_competitions "
                    "ORDER BY start_date DESC NULLS LAST LIMIT 1")
    sources = db.rows("SELECT * FROM v_sources ORDER BY competitions DESC")
    return {"sources": sources, "totals": totals, "by_season": by, "latest_competition": latest}


# ── swimmers ─────────────────────────────────────────────────────

@mcp.tool(annotations=RO)
def search_swimmers(name: str, club: Optional[str] = None, birth_year: Optional[int] = None,
                    gender: Optional[str] = None, limit: int = 20) -> list[dict]:
    """Find swimmers by (part of) their name, optionally filtered by club name, birth year
    and gender (M/F). Returns swimmer_id for the other tools."""
    conds, p = ["swimmer ILIKE %(name)s"], {"name": f"%{name.strip()}%", "limit": min(limit, 100)}
    if club:
        conds.append("club ILIKE %(club)s"); p["club"] = f"%{club.strip()}%"
    if birth_year:
        conds.append("birth_year = %(by)s"); p["by"] = birth_year
    if gender:
        conds.append("gender = %(g)s"); p["g"] = db.gender(gender)
    return db.rows(f"""SELECT swimmer_id, swimmer, birth_year, gender, club, swims, first_race, last_race
                       FROM v_swimmers {_where(conds)}
                       ORDER BY last_race DESC NULLS LAST LIMIT %(limit)s""", p)


@mcp.tool(annotations=RO)
def swimmer_profile(swimmer_id: int, recent: int = 15) -> dict:
    """A swimmer's details, personal best per event and pool course, and most recent swims."""
    info = db.one("SELECT * FROM v_swimmers WHERE swimmer_id = %(id)s", {"id": swimmer_id})
    if not info:
        raise ToolError(f"no swimmer with id {swimmer_id}")
    pbs = db.rows("""SELECT distance, stroke, pool_course, time, time_ms, race_date, competition
                     FROM v_personal_bests WHERE swimmer_id = %(id)s
                     ORDER BY stroke, distance, pool_course""", {"id": swimmer_id})
    last = db.rows("""SELECT race_date, competition, pool_course, distance, stroke, category,
                             place, time, dsq, dns, club
                      FROM v_swims WHERE swimmer_id = %(id)s
                      ORDER BY race_date DESC NULLS LAST, event_num LIMIT %(n)s""",
                   {"id": swimmer_id, "n": min(recent, 100)})
    return {"swimmer": info, "personal_bests": pbs, "recent_swims": last}


@mcp.tool(annotations=RO)
def swimmer_results(swimmer_id: int, distance: Optional[int] = None, stroke: Optional[str] = None,
                    pool_course: Optional[str] = None, season: Optional[int] = None,
                    limit: int = 100) -> list[dict]:
    """Every swim of one swimmer, oldest first (progression), optionally for one event
    (distance + stroke: free/back/breast/fly/im), pool course (SC/LC/SCY) and season."""
    conds, p = ["swimmer_id = %(id)s"], {"id": swimmer_id, "limit": min(limit, db.MAX_ROWS)}
    if distance:
        conds.append("distance = %(d)s"); p["d"] = distance
    if stroke:
        conds.append("stroke = %(s)s"); p["s"] = db.stroke(stroke)
    if pool_course:
        conds.append("pool_course = %(c)s"); p["c"] = db.course(pool_course)
    if season:
        conds.append("season = %(season)s"); p["season"] = season
    return db.rows(f"""SELECT race_date, season, competition, competition_id, pool_course, distance, stroke,
                              category, heat, lane, place, time, time_ms, valid, points, club, splits
                       FROM v_swims {_where(conds)}
                       ORDER BY race_date NULLS LAST, event_num LIMIT %(limit)s""", p)


@mcp.tool(annotations=RO)
def head_to_head(swimmer_ids: list[int]) -> dict:
    """Compare 2-6 swimmers: personal bests side by side and the races they swam together."""
    if not 2 <= len(swimmer_ids) <= 6:
        raise ToolError("give 2 to 6 swimmer ids")
    p = {"ids": swimmer_ids}
    who = db.rows("SELECT swimmer_id, swimmer, birth_year, gender, club FROM v_swimmers "
                  "WHERE swimmer_id = ANY(%(ids)s)", p)
    pbs = db.rows("""SELECT distance, stroke, pool_course, swimmer_id, swimmer, time, time_ms, race_date
                     FROM v_personal_bests WHERE swimmer_id = ANY(%(ids)s)
                     ORDER BY stroke, distance, pool_course, time_ms""", p)
    together = db.rows("""
        SELECT race_date, competition, distance, stroke, category, event_id, swimmer, place, time
        FROM v_swims
        WHERE swimmer_id = ANY(%(ids)s) AND event_id IN (
            SELECT event_id FROM v_swims WHERE swimmer_id = ANY(%(ids)s)
            GROUP BY event_id HAVING count(DISTINCT swimmer_id) > 1)
        ORDER BY race_date DESC, event_id, time_ms NULLS LAST""", p, 200)
    return {"swimmers": who, "personal_bests": pbs, "races_together": together}


# ── clubs ────────────────────────────────────────────────────────

@mcp.tool(annotations=RO)
def search_clubs(name: Optional[str] = None, limit: int = 30) -> list[dict]:
    """Find clubs by (part of) their name; without a name, the clubs with most swimmers."""
    conds, p = [], {"limit": min(limit, 200)}
    if name:
        conds.append("club ILIKE %(n)s"); p["n"] = f"%{name.strip()}%"
    return db.rows(f"""SELECT club_id, club, swimmers_all_time, swimmers_latest_season, last_race
                       FROM v_clubs {_where(conds)}
                       ORDER BY swimmers_latest_season DESC, swimmers_all_time DESC LIMIT %(limit)s""", p)


@mcp.tool(annotations=RO)
def club_roster(club_id: int, season: Optional[int] = None) -> dict:
    """Swimmers who swam for a club, with how often and their best events.
    season: only that season (2026 = 2025-26); default the club's latest season."""
    club = db.one("SELECT * FROM v_clubs WHERE club_id = %(id)s", {"id": club_id})
    if not club:
        raise ToolError(f"no club with id {club_id}")
    if season is None:
        s = db.one("SELECT max(season) AS s FROM v_swims WHERE club_id = %(id)s", {"id": club_id})
        season = s["s"] if s else None
    roster = db.rows("""
        SELECT swimmer_id, swimmer, birth_year, gender, count(*) AS swims,
               count(DISTINCT competition_id) AS competitions, max(race_date) AS last_race
        FROM v_swims WHERE club_id = %(id)s AND season = %(season)s
        GROUP BY 1, 2, 3, 4 ORDER BY gender, birth_year DESC NULLS LAST, swimmer""",
        {"id": club_id, "season": season})
    return {"club": club, "season": season, "swimmers": roster}


# ── competitions ─────────────────────────────────────────────────

@mcp.tool(annotations=RO)
def list_competitions(season: Optional[int] = None, discipline: Optional[str] = None,
                      league: Optional[str] = None, name: Optional[str] = None,
                      limit: int = 50) -> list[dict]:
    """Competitions, newest first. discipline: swimming / masters / open_water.
    league: age level in the source's own words (see data_status). name: part of the name."""
    conds, p = [], {"limit": min(limit, db.MAX_ROWS)}
    if season:
        conds.append("season = %(season)s"); p["season"] = season
    if discipline:
        conds.append("discipline = %(d)s"); p["d"] = discipline.strip().lower()
    if league:
        conds.append("league = %(l)s"); p["l"] = league.strip().lower()
    if name:
        conds.append("name ILIKE %(n)s"); p["n"] = f"%{name.strip()}%"
    return db.rows(f"""SELECT competition_id, source, name, start_date, end_date, season, discipline, league,
                              pool_course, events, individual_results, relay_results
                       FROM v_competitions {_where(conds)}
                       ORDER BY start_date DESC NULLS LAST LIMIT %(limit)s""", p)


@mcp.tool(annotations=RO)
def competition_results(competition_id: int, distance: Optional[int] = None, stroke: Optional[str] = None,
                        gender: Optional[str] = None, category: Optional[str] = None,
                        include_relays: bool = True, limit: int = 300) -> dict:
    """Results of one competition (competition_id from list_competitions), by event and place.
    Filter by distance, stroke, gender (M/F/MIX) or part of the category text (e.g. "12")."""
    comp = db.one("SELECT * FROM v_competitions WHERE competition_id = %(id)s", {"id": competition_id})
    if not comp:
        raise ToolError(f"no competition with id {competition_id}")
    conds, p = ["competition_id = %(id)s"], {"id": competition_id, "limit": min(limit, db.MAX_ROWS)}
    if distance:
        conds.append("distance = %(d)s"); p["d"] = distance
    if stroke:
        conds.append("stroke = %(s)s"); p["s"] = db.stroke(stroke)
    if gender:
        conds.append("event_gender = %(g)s"); p["g"] = db.gender(gender)
    if category:
        conds.append("category ILIKE %(cat)s"); p["cat"] = f"%{category.strip()}%"
    ind = db.rows(f"""SELECT event_num, distance, stroke, event_gender, category, place, swimmer,
                             swimmer_id, birth_year, club, time, dsq, dns, points
                      FROM v_swims {_where(conds)}
                      ORDER BY event_num, place NULLS LAST, time_ms NULLS LAST LIMIT %(limit)s""", p)
    rel: list[dict] = []
    if include_relays:
        rconds = [c.replace("distance", "leg_distance") for c in conds]
        rel = db.rows(f"""SELECT event_num, leg_distance, stroke, event_gender, category, place,
                                 club, swimmers, time, dsq, dns
                          FROM v_relays {_where(rconds)}
                          ORDER BY event_num, place NULLS LAST LIMIT %(limit)s""", p)
    return {"competition": comp, "individual": ind, "relays": rel}


# ── rankings ─────────────────────────────────────────────────────

@mcp.tool(annotations=RO)
def event_rankings(distance: int, stroke: str, pool_course: Optional[str] = None,
                   gender: Optional[str] = None, season: Optional[int] = None,
                   league: Optional[str] = None, discipline: Optional[str] = None,
                   birth_year: Optional[int] = None, age_min: Optional[int] = None,
                   age_max: Optional[int] = None, club: Optional[str] = None,
                   limit: int = 25) -> list[dict]:
    """Ranking: each swimmer's best time in one event (e.g. 100 free), fastest first.
    Filters: pool_course SC/LC/SCY (recommended: times differ), gender M/F, season, league,
    discipline, birth_year, age range (age reached in the year of the race), part of club name."""
    conds = ["valid", "distance = %(d)s", "stroke = %(s)s"]
    p: dict[str, Any] = {"d": distance, "s": db.stroke(stroke), "limit": min(limit, 200)}
    if pool_course:
        conds.append("pool_course = %(c)s"); p["c"] = db.course(pool_course)
    if gender:
        conds.append("gender = %(g)s"); p["g"] = db.gender(gender)
    if season:
        conds.append("season = %(season)s"); p["season"] = season
    if league:
        conds.append("league = %(l)s"); p["l"] = league.strip().lower()
    if discipline:
        conds.append("discipline = %(disc)s"); p["disc"] = discipline.strip().lower()
    if birth_year:
        conds.append("birth_year = %(by)s"); p["by"] = birth_year
    if age_min is not None:
        conds.append("age_in_year >= %(amin)s"); p["amin"] = age_min
    if age_max is not None:
        conds.append("age_in_year <= %(amax)s"); p["amax"] = age_max
    if club:
        conds.append("club ILIKE %(club)s"); p["club"] = f"%{club.strip()}%"
    return db.rows(f"""
        WITH best AS (
            SELECT DISTINCT ON (swimmer_id) swimmer_id, swimmer, birth_year, gender, club,
                   time, time_ms, pool_course, race_date, competition
            FROM v_swims {_where(conds)}
            ORDER BY swimmer_id, time_ms, race_date)
        SELECT rank() OVER (ORDER BY time_ms) AS rank, * FROM best
        ORDER BY time_ms LIMIT %(limit)s""", p)


@mcp.tool(annotations=RO)
def relay_results(club: Optional[str] = None, competition_id: Optional[int] = None,
                  season: Optional[int] = None, stroke: Optional[str] = None,
                  gender: Optional[str] = None, limit: int = 50) -> list[dict]:
    """Relay results with the 4 swimmers in leg order. Filter by part of the club name,
    competition_id, season, stroke (free or medley) and gender (M/F/MIX)."""
    conds, p = [], {"limit": min(limit, db.MAX_ROWS)}
    if club:
        conds.append("club ILIKE %(club)s"); p["club"] = f"%{club.strip()}%"
    if competition_id:
        conds.append("competition_id = %(id)s"); p["id"] = competition_id
    if season:
        conds.append("season = %(season)s"); p["season"] = season
    if stroke:
        conds.append("stroke = %(s)s"); p["s"] = db.stroke(stroke)
    if gender:
        conds.append("event_gender = %(g)s"); p["g"] = db.gender(gender)
    return db.rows(f"""SELECT race_date, competition, competition_id, pool_course, leg_distance, stroke,
                              event_gender, category, club, swimmers, place, time, dsq, dns
                       FROM v_relays {_where(conds)}
                       ORDER BY race_date DESC NULLS LAST, event_num, place NULLS LAST
                       LIMIT %(limit)s""", p)


# ── escape hatch ─────────────────────────────────────────────────

@mcp.tool(annotations=RO)
def query_sql(sql: str) -> dict:
    """Run one read-only SELECT over the v_* views (read swim://schema for columns) when no
    other tool answers the question. At most 500 rows, 15 s. Tables other than the views
    are not readable."""
    s = db.checked_select(sql)
    out = db.rows(s, None, db.MAX_ROWS + 1)
    return {"rows": out[:db.MAX_ROWS], "row_count": min(len(out), db.MAX_ROWS),
            "truncated": len(out) > db.MAX_ROWS}


# ── resources ────────────────────────────────────────────────────

@mcp.resource("swim://schema", name="schema", mime_type="text/markdown",
              description="The v_* views the tools and query_sql read, with their columns.")
def schema() -> str:
    cols = db.rows("""SELECT table_name, column_name, data_type FROM information_schema.columns
                      WHERE table_schema = 'public' AND table_name LIKE 'v\\_%'
                      ORDER BY table_name, ordinal_position""", None, 2000)
    out, cur = ["# Swimming database views (read-only)\n"], None
    for c in cols:
        if c["table_name"] != cur:
            cur = c["table_name"]
            out.append(f"\n## {cur}\n")
        out.append(f"- `{c['column_name']}` {c['data_type']}")
    out.append("\nHelper: `fmt_time(ms)` -> '1:05.43'.")
    return "\n".join(out)


GLOSSARY = """\
# Glossary

- **source**: where results come from (a federation or league); see data_status for its notes.
- **discipline**: swimming (pool), masters, open_water.
- **league**: age level of a competition, in the source's own words; unknown when not stated.
- **pool_course**: SC = 25 m, LC = 50 m, SCY = 25 yards, null = not known. Times differ between courses.
- **season**: named by the year it ends; 2026 = season 2025-26.
- **stroke**: free, back, breast, fly, im (individual medley); relays: free or medley.
- **leg_distance**: distance of one relay leg (4x50 -> 50).
- **category**: race category as published, in the source's language.
  age_kind: age (each swimmer's age), sum (masters relays: sum of ages), birth_year, open.
- **age_in_year**: race year minus birth year. Some federations use the exact age on a set date.
- **gender** of a race: M, F, MIX, or ? when the source does not say.
- **valid**: has a time and is not DSQ / DNS.
"""


@mcp.resource("swim://glossary", name="glossary", mime_type="text/markdown",
              description="Terms used in the data: leagues, seasons, courses, strokes, categories.")
def glossary() -> str:
    return GLOSSARY


# ── prompts ──────────────────────────────────────────────────────

@mcp.prompt(title="Swimmer season report")
def swimmer_report(swimmer_name: str, season: str = "latest") -> str:
    """Report on one swimmer's season: results, personal bests, progress."""
    return (f"Write a season report for the swimmer {swimmer_name} (season: {season}). "
            "Find them with search_swimmers (ask me if several match), then use swimmer_profile "
            "and swimmer_results. Cover: competitions swum, best times per event and course, "
            "personal bests set this season, progress versus last season, and their ranking "
            "in their age group with event_rankings. Use tables.")


@mcp.prompt(title="Club season summary")
def club_summary(club_name: str, season: str = "latest") -> str:
    """Summary of a club's season: swimmers, results, top performers, relays."""
    return (f"Summarise the season ({season}) of the club {club_name}. Find it with search_clubs, "
            "then use club_roster, relay_results and event_rankings filtered by club. Cover: number "
            "of swimmers by gender and age, the club's top 3 swimmers per main event, podium places, "
            "and relay results.")


@mcp.prompt(title="Compare swimmers")
def compare_swimmers(names: str) -> str:
    """Compare swimmers (comma separated names)."""
    return (f"Compare these swimmers: {names}. Find their ids with search_swimmers, then use "
            "head_to_head. Show personal bests side by side per event and course, and who won "
            "when they swam the same race.")


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http")
    if transport == "stdio":
        mcp.run("stdio")
        return
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8000"))
    # Allow local clients and other containers on the compose network (DNS-rebinding protection).
    extra = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["localhost:*", "127.0.0.1:*", "[::1]:*", "mcp:*", *extra],
        allowed_origins=["http://localhost:*", "http://127.0.0.1:*", "http://[::1]:*"],
    )
    mcp.run("streamable-http", host=host, port=port, streamable_http_path="/mcp",
            transport_security=security)


if __name__ == "__main__":
    main()
