# Contributing

New sources are the most useful contribution. Fixes and questions are welcome too: open an issue first for
anything large.

## Rules

1. **No real results or names in the repository**, including tests, issues, screenshots and commit messages.
   Invent swimmers, as in `scraper/sources/example/meets/`.
2. **Respect the sites.** Use `http_client` for every download, keep the delays, don't imitate a browser, and
   don't get around logins, blocks or CAPTCHAs. In your pull request, say what the site's terms and
   `robots.txt` allow.
3. **Keep the core neutral.** Anything specific to one country or platform belongs in its folder under
   `scraper/sources/`.

## Workflow

1. Follow "Add your own source" in the [README](README.md#add-your-own-source), or make your change.
2. Add a test for it.
3. Run `./test`. It needs Docker, but no website and no database.
4. Check `git status` before committing: nothing from `data/` may appear.

To report a wrong result, name the source, competition id and event number, not the swimmer.
