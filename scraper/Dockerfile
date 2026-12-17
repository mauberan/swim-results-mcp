# Scraper image: Python, plus Chromium for sources that need a browser (Israeli splits).
#
# Microsoft's Playwright image already has Chromium and every system library it
# needs, for Intel and Apple Silicon. (`playwright install --with-deps` on
# python:3.12-slim fails: that image is now Debian 13, which Playwright's
# dependency installer does not support.) Keep the tag equal to the playwright
# version in requirements.txt.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
ENTRYPOINT ["python"]
CMD ["pipeline.py", "--help"]
