-- Tables written by the scraper. Docker runs this once, on a new database.
-- The MCP server never reads these tables, only the views in 002_views.sql.

-- One row per results source (see scraper/sources/).
CREATE TABLE sources (
    key                TEXT PRIMARY KEY,        -- "isr"
    name               TEXT NOT NULL,
    country            TEXT,
    language           TEXT,                    -- language of names and categories
    home_url           TEXT,
    season_start_month INT  NOT NULL DEFAULT 9, -- 1 = seasons are calendar years
    notes              TEXT                     -- terms an AI client should know
);

-- source_id = the competition's id at the source; results_ref = id of its results there, if different.
-- season is named by the year it ends (2026 = 2025-26).
-- pool_course: SC = 25 m, LC = 50 m, SCY = 25 yards, NULL = unknown.
-- league = age level, in the source's own words.
-- *_source says where the value came from; set it to 'manual' to keep a value you set by hand.
CREATE TABLE competitions (
    id             SERIAL PRIMARY KEY,
    source         TEXT   NOT NULL REFERENCES sources(key),
    source_id      TEXT   NOT NULL,
    results_ref    TEXT,
    name           TEXT   NOT NULL,
    start_date     DATE,
    end_date       DATE,
    season         INT,
    sport_type     TEXT,
    discipline     TEXT   NOT NULL DEFAULT 'swimming'
                   CHECK (discipline IN ('swimming', 'masters', 'open_water')),
    pool_course    TEXT   CHECK (pool_course IN ('SC', 'LC', 'SCY')),
    pool_course_source TEXT NOT NULL DEFAULT 'none',
    league         TEXT   NOT NULL DEFAULT 'unknown',
    league_source  TEXT   NOT NULL DEFAULT 'none',
    scraped_at     TIMESTAMPTZ DEFAULT now(),
    UNIQUE (source, source_id)
);

CREATE TABLE clubs (
    id     SERIAL PRIMARY KEY,
    source TEXT   NOT NULL REFERENCES sources(key),
    name   TEXT   NOT NULL,
    UNIQUE (source, name)
);

-- Identified by the source's swimmer id, or by name + birth year when it has none.
-- club_id = latest known club; the club at the time of a race is on results.
CREATE TABLE swimmers (
    id          SERIAL PRIMARY KEY,
    source      TEXT   NOT NULL REFERENCES sources(key),
    source_id   TEXT,
    full_name   TEXT   NOT NULL,
    birth_year  INT,
    club_id     INT    REFERENCES clubs(id),
    gender      VARCHAR(5)
);
CREATE UNIQUE INDEX swimmers_by_source_id ON swimmers (source, source_id) WHERE source_id IS NOT NULL;
CREATE UNIQUE INDEX swimmers_by_name ON swimmers (source, full_name, birth_year)
    NULLS NOT DISTINCT WHERE source_id IS NULL;

-- One row per race. category = text as published; age_* = what was read from it:
--   age_kind age         swimmers' ages between age_min and age_max (NULL = no limit)
--            sum         relay: sum of the swimmers' ages (masters)
--            birth_year  swimmers born between birth_year_min and birth_year_max
--            open / unknown
-- distance = metres, or yards when the pool course is SCY; for relays, one leg.
CREATE TABLE events (
    id              SERIAL   PRIMARY KEY,
    competition_id  INT      NOT NULL REFERENCES competitions(id) ON DELETE CASCADE,
    source_event_id TEXT,
    event_num       INT,
    name            TEXT     NOT NULL,
    distance        INT,
    stroke          VARCHAR(30),
    gender          VARCHAR(10),
    category        TEXT,
    age_kind        TEXT     NOT NULL DEFAULT 'unknown',
    age_min         INT,
    age_max         INT,
    birth_year_min  INT,
    birth_year_max  INT,
    is_relay        BOOLEAN  NOT NULL DEFAULT FALSE,
    race_date       DATE,
    start_time      TEXT,
    UNIQUE (competition_id, source_event_id)
);

-- -----------------------------------------------------------------------------
-- heats
-- -----------------------------------------------------------------------------
CREATE TABLE heats (
    id       SERIAL  PRIMARY KEY,
    event_id INT     NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    heat_num INT     NOT NULL,
    UNIQUE (event_id, heat_num)
);

-- -----------------------------------------------------------------------------
-- results
-- One row per swimmer per heat. Core individual fact table.
-- club_id = club at time of race (not necessarily swimmer's current club)
-- time_ms = milliseconds (e.g. "25.43" → 25430). NULL if DSQ or DNS.
-- splits  = JSONB: {"1": "25.43", "2": "51.22", ...} (ascending cumulative)
-- -----------------------------------------------------------------------------
CREATE TABLE results (
    id            SERIAL   PRIMARY KEY,
    heat_id       INT      NOT NULL REFERENCES heats(id) ON DELETE CASCADE,
    swimmer_id    INT      NOT NULL REFERENCES swimmers(id),
    club_id       INT      REFERENCES clubs(id),
    lane          INT,
    time_ms       INT,
    dsq           BOOLEAN  NOT NULL DEFAULT FALSE,
    dns           BOOLEAN  NOT NULL DEFAULT FALSE,
    place         INT,
    points        INT,
    team_points   INT,
    reaction_time VARCHAR(20),
    splits        JSONB,
    scraped_at    TIMESTAMPTZ DEFAULT now(),
    UNIQUE (heat_id, swimmer_id)
);

-- -----------------------------------------------------------------------------
-- relay_results
-- One row per relay team per heat.
-- swimmer_ids = ordered INT array: leg 0..3, each a FK to swimmers.id
-- -----------------------------------------------------------------------------
CREATE TABLE relay_results (
    id           SERIAL   PRIMARY KEY,
    heat_id      INT      NOT NULL REFERENCES heats(id) ON DELETE CASCADE,
    club_id      INT      NOT NULL REFERENCES clubs(id),
    swimmer_ids  INT[]    NOT NULL,
    lane         INT,
    time_ms      INT,
    dsq          BOOLEAN  NOT NULL DEFAULT FALSE,
    dns          BOOLEAN  NOT NULL DEFAULT FALSE,
    place        INT,
    points       INT,
    team_points  INT,
    splits       JSONB,
    scraped_at   TIMESTAMPTZ DEFAULT now(),
    UNIQUE (heat_id, club_id, lane)
);

-- -----------------------------------------------------------------------------
-- indexes
-- -----------------------------------------------------------------------------
CREATE INDEX idx_results_swimmer            ON results(swimmer_id);
CREATE INDEX idx_results_heat               ON results(heat_id);
CREATE INDEX idx_results_swimmer_time_valid ON results(swimmer_id, time_ms)
    WHERE time_ms IS NOT NULL AND dsq = FALSE AND dns = FALSE;
CREATE INDEX idx_competitions_date          ON competitions(start_date);
CREATE INDEX idx_competitions_discipline    ON competitions(discipline);
CREATE INDEX idx_competitions_league        ON competitions(league);
CREATE INDEX idx_events_competition         ON events(competition_id);
CREATE INDEX idx_events_stroke_distance     ON events(stroke, distance);
CREATE INDEX idx_heats_event                ON heats(event_id);
CREATE INDEX idx_relay_results_heat         ON relay_results(heat_id);
CREATE INDEX idx_relay_results_club         ON relay_results(club_id);
