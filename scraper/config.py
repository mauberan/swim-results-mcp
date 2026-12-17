"""Settings shared by every source. All of them can be set in .env (see docker-compose.yml)."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
JSON_DIR  = DATA_DIR / "json"     # <source>/<competition id>.json: one parsed competition per file
CSV_DIR   = DATA_DIR / "csv"      # the same results as flat tables
PDF_DIR   = DATA_DIR / "pdfs"     # downloaded results PDFs
CACHE_DIR = DATA_DIR / "cache"    # downloaded pages: re-parsing never downloads them again
SKIP_DIR  = DATA_DIR / "skip"     # <source>/<competition id>.json: finished meets without results

for d in (JSON_DIR, CSV_DIR, PDF_DIR, CACHE_DIR, SKIP_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Politeness. Please keep these slow: results sites are small and shared.
#   REQUEST_DELAY      seconds before every request, plus up to 50% random jitter
#   COMPETITION_PAUSE  extra seconds between competitions
#   MAX_RETRIES        retries after 429/5xx/connection errors, waiting RETRY_BASE x 2^n
#                      seconds (or the server's Retry-After); then the run stops cleanly
#                      and the next run resumes where it stopped.
REQUEST_DELAY     = float(os.environ.get("REQUEST_DELAY", "2"))
COMPETITION_PAUSE = float(os.environ.get("COMPETITION_PAUSE", "15"))
MAX_RETRIES       = int(os.environ.get("MAX_RETRIES", "4"))
RETRY_BASE        = float(os.environ.get("RETRY_BASE", "60"))

# Says who is asking, so a site owner can recognise the tool. Don't imitate a browser.
USER_AGENT = os.environ.get("USER_AGENT") or \
    "swim-results-mcp/0.1 (+https://github.com/mauberan/swim-results-mcp)"
