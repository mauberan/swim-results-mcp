# swim-results-mcp

Ask Claude, or any other MCP client, questions about your swimming league's results:

> Who are the 10 fastest 12-year-old girls in 50 free short course this season?
>
> Compare these two swimmers and show the races they swam together.
>
> Summarise our club's season, with personal bests and relay results.

It downloads competition results, stores them in a PostgreSQL database on your own computer,
and serves them to AI clients through a read-only [MCP](https://modelcontextprotocol.io) server.

```
results website ──> source (parser) ──> standard record ──> PostgreSQL ──> MCP server ──> Claude
                    one per platform    JSON files          views          12 tools
```

The first source covers Israel (isr.org.il and loglig.com). The rest of the project knows
nothing about Israel: [add a source](#add-your-own-source) for your federation, and the
database, rankings and tools work for it too.

**This repository contains code only, no results.** Please read [Responsible use](#responsible-use)
before downloading anything.

## Quick start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (or Docker with Compose).
The scripts are for macOS and Linux; on Windows, run them in WSL.

```bash
git clone https://github.com/mauberan/swim-results-mcp.git
cd swim-results-mcp
cp .env.example .env             # then change the two passwords in it
docker compose up -d --build     # database, database browser, MCP server
./scrape --source example        # loads a small invented meet, no website involved
```

The scraper image includes a browser and takes about 4 GB.

Now connect a client:

- **Claude Code:** `claude mcp add --transport http swim-results http://localhost:8000/mcp`
- **Claude Desktop:** add this to `claude_desktop_config.json` (Settings > Developer > Edit Config;
  needs Node.js 18 or newer), then restart Claude:

  ```json
  { "mcpServers": { "swim-results": { "command": "npx", "args": ["-y", "mcp-remote", "http://localhost:8000/mcp"] } } }
  ```
- **By hand:** `npx @modelcontextprotocol/inspector`, transport *Streamable HTTP*, the same URL.

Ask: "What swimming results do you have?" To remove the invented meet later, start with an empty
database: `docker compose down -v`, delete `data/json/example`, then `docker compose up -d`.

## Commands

| Command | Does |
| --- | --- |
| `./scrape` | download results, save them in `data/`, write them to the database |
| `./load` | write saved results to the database, without downloading |
| `./report` | check saved results: `data/report/report.md` lists unknown categories, odd times and samples |
| `./competitions` | list a source's competitions without downloading results |
| `./psql` | SQL prompt |
| `./db-apply` | re-create the views and the read-only login after editing `db/` |
| `./test` | run the tests |

Useful `./scrape` options (`./scrape --help` shows all, including those of the chosen source):

```bash
./scrape --source isr --seasons 2025-2026    # seasons are named by the year they end: 2026 = 2025-26
./scrape --competitions 16713,16714          # only these competitions
./scrape --limit 3 --no-db                   # try 3 competitions, files only
./scrape --force                             # parse again, from saved downloads where possible
```

Without `--source`, the Israeli source is used; without `--seasons`, the last 5 seasons.
Every competition is saved as soon as it is done and skipped next time, so you can stop and
rerun the same command whenever you like.

## MCP tools

| Tool | Answers |
| --- | --- |
| `data_status` | what is loaded: sources and their language, seasons, leagues, counts |
| `search_swimmers`, `swimmer_profile`, `swimmer_results` | find a swimmer, personal bests, all swims |
| `head_to_head` | 2 to 6 swimmers side by side, and the races they swam together |
| `search_clubs`, `club_roster` | clubs, and a club's swimmers in a season |
| `list_competitions`, `competition_results` | meets and their results |
| `event_rankings` | best time per swimmer in one event, by course, gender, season, league, age, club |
| `relay_results` | relay results with the swimmers in leg order |
| `query_sql` | one read-only `SELECT` over the views, for anything else (500 rows, 15 s) |

There are also resources (`swim://schema`, `swim://glossary`) and prompts (`swimmer_report`,
`club_summary`, `compare_swimmers`).

The server logs in to the database as `mcp_reader`, which can read the `v_*` views and nothing
else. It has no login of its own, so it listens on your computer only. Keep it that way unless
you put authentication in front of it.

## Add your own source

A source teaches the project one results website or file format. It has three jobs:

| Method | Job | Returns |
| --- | --- | --- |
| `list_competitions(seasons)` | which competitions exist | a list of `CompetitionRef` |
| `fetch(ref)` | download one competition's results | anything `parse` can read; `None` if there are none |
| `parse(ref, raw, registry)` | turn them into the standard record | a `CompetitionDocument` |

1. **Check that you may use the site.** Read its terms and `robots.txt`, and ask the owner when in doubt.
2. **Copy the template.** `scraper/sources/example/` is a complete source that reads invented CSV files:

   ```bash
   cp -r scraper/sources/example scraper/sources/mysource
   ```
3. **Describe it.** In `__init__.py`, rename the class and set `key`, `name`, `country`, `language`,
   `season_start_month` and `notes`. Claude reads the language and notes to know how to search and
   what your leagues mean.
4. **Write the three methods.**
   - Download with `http_client.get_text(url, cache=ref.is_final())`, or `http_client.get(url)` for
     PDFs. It paces requests, retries politely and caches finished meets.
   - Translate your site's words into the standard values listed at the top of
     `scraper/models.py`: strokes, genders, pool courses (`SC`, `LC`, `SCY`), times like `1:05.43`.
   - Let `DocumentBuilder` do the bookkeeping: `b.race(...)`, `b.result(...)`, `b.relay(...)`, `b.build()`.
5. **Register it** in `scraper/sources/__init__.py`:

   ```python
   "mysource": "sources.mysource:MySource",
   ```
6. **Test it.** Copy `scraper/tests/test_example_source.py`, use a small sample **with invented names**,
   and keep the `check_document(doc) == []` test: it verifies that your record follows the rules.
   Run `./test`.
7. **Try it on a few real meets** and compare them with the website:

   ```bash
   ./scrape --source mysource --limit 3 --no-db
   ./report --source mysource
   ```

To extend an existing parser instead, for another site that also runs on loglig for example, subclass its
source (`class OtherSource(IsrSource)`), change what differs, and register it under its own key.

Optional hooks: `add_arguments` / `configure` for extra `./scrape` options, and `reclassify` to
re-read leagues or ages from saved text, so a fix applies with `./load`. The Israeli source uses all of them.

## The Israeli source

Competitions come from isr.org.il and results from loglig.com. It reads pool swimming and masters by
default; add open water with `--disciplines swimming,masters,open_water`.

- By default it downloads **one results PDF per meet**. `--via html` reads one page per race instead, about
  80 requests per meet, and gives loglig's swimmer ids; `--splits` adds splits and reaction times.
- **Use one way per database.** The PDFs have no swimmer ids, so swimmers are identified by name and
  birth year. Mixing both ways would list the same swimmer twice.
- Pool course and league are read from the competition's name, else `unknown`. Correct single meets in
  `scraper/sources/isr/config/pool_courses.csv` and `leagues.csv`, then run `./load`.
- Meets before 2021 only have separate PDFs on isr.org.il and are skipped.
- Masters relays often rank men's and women's teams in one race, so the race's gender is `?`.

`./sample` downloads seven different kinds of meets and writes a report, which is a good first check.

## Responsible use

- **The results belong to their publishers.** Neither isr.org.il nor loglig.com has endorsed this project.
  On 17 December 2026, the [robots.txt of isr.org.il](https://www.isr.org.il/robots.txt) allowed general access,
  said no to AI training and limited AI use to "reference"; loglig.com published no robots.txt.
  Check the current terms yourself, and ask for permission before doing more than personal or club use.
- **Don't train AI models on the results, and don't republish them.**
- **Download slowly.** The scraper sends one request at a time, waits between them, stops when a site
  refuses, and says who it is. Don't lower the delays. If you run your own version, set `USER_AGENT`
  in `.env` to your own contact page.
- **Privacy.** Results contain names and birth years of real people, many of them children. Keep them on your
  own computer, don't share `data/` or database copies, and delete what you no longer need. Privacy law
  may apply to you. Answers to your questions pass through the AI client you connect, so check its data settings.

## How it is organised

| Path | What |
| --- | --- |
| `scraper/models.py` | the standard record and its rules |
| `scraper/sources/` | `base.py` (interface), `example/` (template), `isr/` (Israel) |
| `scraper/pipeline.py`, `http_client.py`, `storage.py`, `report.py` | shared by every source |
| `scraper/db/` | writes records to PostgreSQL |
| `db/` | tables, views, read-only login |
| `mcp/` | the MCP server |
| `data/` | downloads and results; created on first use, ignored by git |

After changing `db/001_schema.sql`, start with an empty database: `docker compose down -v`,
`docker compose up -d`, `./load`. For the views, `./db-apply` is enough.

## Plans

- Import from CSV and [Lenex](https://wiki.swimrankings.net/index.php/swimrankings:Lenex) files
- Relay line-up optimiser as MCP tools

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md). The code is under the [MIT license](LICENSE), which does not cover the results.
