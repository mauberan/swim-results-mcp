-- =============================================================================
-- 002_views.sql: the query layer.
-- The MCP server (and you, in SQL) read these views, never the raw tables, so
-- the scraper's tables can change without breaking the tools.
-- Safe to re-run: ./db-apply
-- =============================================================================

-- 65430 -> '1:05.43', 25430 -> '25.43'
CREATE OR REPLACE FUNCTION fmt_time(ms INT) RETURNS TEXT
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN ms IS NULL THEN NULL
        WHEN ms >= 60000 THEN (ms / 60000)::TEXT || ':' || lpad(to_char((ms % 60000) / 1000.0, 'FM00.00'), 5, '0')
        ELSE to_char(ms / 1000.0, 'FM90.00')
    END
$$;

CREATE OR REPLACE VIEW v_sources AS
SELECT s.key AS source, s.name, s.country, s.language, s.home_url, s.season_start_month, s.notes,
       (SELECT count(*) FROM competitions c WHERE c.source = s.key) AS competitions
FROM sources s;

-- One row per competition, with counts.
CREATE OR REPLACE VIEW v_competitions AS
SELECT c.id                                     AS competition_id,
       c.source,
       c.source_id,
       c.name,
       c.discipline,
       c.league,
       c.pool_course,
       c.start_date,
       c.end_date,
       c.season,
       (SELECT count(*) FROM events e WHERE e.competition_id = c.id)                   AS events,
       (SELECT count(*) FROM events e JOIN heats h ON h.event_id = e.id
                         JOIN results r ON r.heat_id = h.id WHERE e.competition_id = c.id) AS individual_results,
       (SELECT count(*) FROM events e JOIN heats h ON h.event_id = e.id
                         JOIN relay_results rr ON rr.heat_id = h.id WHERE e.competition_id = c.id) AS relay_results
FROM competitions c;

-- One row per individual swim. The main fact view.
CREATE OR REPLACE VIEW v_swims AS
SELECT r.id                                     AS result_id,
       c.source,
       c.id                                     AS competition_id,
       c.name                                   AS competition,
       c.discipline,
       c.league,
       c.pool_course,
       e.race_date,
       c.season,
       e.id                                     AS event_id,
       e.event_num,
       e.distance,
       e.stroke,
       e.gender                                 AS event_gender,
       e.category,
       e.age_kind,
       e.age_min,
       e.age_max,
       s.id                                     AS swimmer_id,
       s.full_name                              AS swimmer,
       s.birth_year,
       s.gender,
       EXTRACT(YEAR FROM COALESCE(e.race_date, c.start_date))::INT - s.birth_year AS age_in_year,
       cl.id                                    AS club_id,
       cl.name                                  AS club,
       h.heat_num                               AS heat,
       r.lane,
       r.place,
       r.time_ms,
       fmt_time(r.time_ms)                      AS time,
       r.dsq,
       r.dns,
       r.points,
       r.reaction_time,
       r.splits,
       (r.time_ms IS NOT NULL AND NOT r.dsq AND NOT r.dns) AS valid
FROM results r
JOIN heats h        ON h.id = r.heat_id
JOIN events e       ON e.id = h.event_id
JOIN competitions c ON c.id = e.competition_id
JOIN swimmers s     ON s.id = r.swimmer_id
LEFT JOIN clubs cl  ON cl.id = r.club_id
WHERE NOT e.is_relay;

-- One row per relay team result, swimmers in leg order.
CREATE OR REPLACE VIEW v_relays AS
SELECT rr.id                                    AS relay_result_id,
       c.source,
       c.id                                     AS competition_id,
       c.name                                   AS competition,
       c.discipline,
       c.league,
       c.pool_course,
       e.race_date,
       c.season,
       e.id                                     AS event_id,
       e.event_num,
       e.distance                               AS leg_distance,
       e.stroke,
       e.gender                                 AS event_gender,
       e.category,
       e.age_kind,
       e.age_min,
       e.age_max,
       cl.id                                    AS club_id,
       cl.name                                  AS club,
       rr.swimmer_ids,
       ARRAY(SELECT s.full_name FROM unnest(rr.swimmer_ids) WITH ORDINALITY u(id, leg)
             JOIN swimmers s ON s.id = u.id ORDER BY u.leg) AS swimmers,
       h.heat_num                               AS heat,
       rr.lane,
       rr.place,
       rr.time_ms,
       fmt_time(rr.time_ms)                     AS time,
       rr.dsq,
       rr.dns,
       rr.points,
       (rr.time_ms IS NOT NULL AND NOT rr.dsq AND NOT rr.dns) AS valid
FROM relay_results rr
JOIN heats h        ON h.id = rr.heat_id
JOIN events e       ON e.id = h.event_id
JOIN competitions c ON c.id = e.competition_id
LEFT JOIN clubs cl  ON cl.id = rr.club_id;

-- Best valid time per swimmer, event and pool course (NULL course = unknown).
CREATE OR REPLACE VIEW v_personal_bests AS
SELECT DISTINCT ON (swimmer_id, distance, stroke, pool_course)
       swimmer_id, swimmer, birth_year, gender, club AS club_at_swim,
       distance, stroke, pool_course,
       time_ms, time, race_date, source, competition_id, competition
FROM v_swims
WHERE valid
ORDER BY swimmer_id, distance, stroke, pool_course, time_ms, race_date;

-- Swimmers with their latest club and activity span.
CREATE OR REPLACE VIEW v_swimmers AS
SELECT s.id                                     AS swimmer_id,
       s.source,
       s.source_id,
       s.full_name                              AS swimmer,
       s.birth_year,
       s.gender,
       last.club,
       last.club_id,
       stats.swims,
       stats.first_race,
       stats.last_race
FROM swimmers s
LEFT JOIN LATERAL (
    SELECT count(*) AS swims, min(race_date) AS first_race, max(race_date) AS last_race
    FROM v_swims v WHERE v.swimmer_id = s.id
) stats ON TRUE
LEFT JOIN LATERAL (
    SELECT v.club, v.club_id FROM v_swims v
    WHERE v.swimmer_id = s.id ORDER BY v.race_date DESC NULLS LAST LIMIT 1
) last ON TRUE;

-- Clubs with swimmer counts per season.
CREATE OR REPLACE VIEW v_clubs AS
SELECT cl.id AS club_id, cl.name AS club, cl.source,
       count(DISTINCT v.swimmer_id)                                   AS swimmers_all_time,
       count(DISTINCT v.swimmer_id) FILTER (WHERE v.season = latest.season) AS swimmers_latest_season,
       max(v.race_date)                                               AS last_race
FROM clubs cl
LEFT JOIN v_swims v ON v.club_id = cl.id
LEFT JOIN (SELECT source, max(season) AS season FROM competitions GROUP BY source) latest ON latest.source = cl.source
GROUP BY cl.id, cl.name, cl.source;
