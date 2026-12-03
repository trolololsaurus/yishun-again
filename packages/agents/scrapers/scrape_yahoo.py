"""
Yahoo News Singapore scraper — HTML scrape of the /singapore/ listing
(spec: msm, 120-minute interval).

Yahoo's RSS (https://sg.news.yahoo.com/rss/) froze on 2026-09-24 — it still
answers 200 with the same five items from that day, so the old RSS scraper
reported "ok, 0 Yishun items" for ten weeks. Its Google-News sitemap went to an
empty <urlset/> around the same time. The /singapore/ listing is live (~50
article links), and each article carries JSON-LD datePublished, which
resolve_published_at() reads.
"""

import json
import logging
import re
import sys
import time
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from . import BROWSER_HEADERS, ScraperError, content_matches_keywords, resolve_published_at
from .fetch_strategy import fetch_with_fallback

logger = logging.getLogger(__name__)

SOURCE_NAME    = "Yahoo News Singapore"
SOURCE_TYPE    = "msm"
_LISTING_URL   = "https://sg.news.yahoo.com/singapore/"
_BASE_URL      = "https://sg.news.yahoo.com"
_ARTICLE_RE    = re.compile(r"-\d{9}\.html$")
_CONTENT_LIMIT = 3_000
_TIMEOUT       = 15
_DELAY         = 2


def _fetch(client: httpx.Client, url: str) -> bytes | None:
    try:
        resp = client.get(url, timeout=_TIMEOUT)
        resp.raise_for_status()
        return resp.content
    except Exception as exc:
        logger.warning("Yahoo fetch failed (%s): %s", url, exc)
        return None


def _parse_listing(html: bytes) -> dict[str, str]:
    """url -> all anchor text seen for it, plus its slug.

    One article appears under several anchors (a bare one, one prefixed with
    the syndicating outlet, a truncated teaser), so no single anchor is a clean
    headline. The joined text is only for keyword matching; the title comes from
    the article page.
    """
    soup = BeautifulSoup(html, "lxml")
    found: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        parts = urlsplit(urljoin(_BASE_URL, a["href"].strip()))
        if parts.netloc != "sg.news.yahoo.com" or not _ARTICLE_RE.search(parts.path):
            continue
        url = f"{_BASE_URL}{parts.path}"
        found.setdefault(url, parts.path.replace("-", " "))
        found[url] += " " + a.get_text(" ", strip=True)
    return found


def _parse_article(html: bytes) -> tuple[str, str]:
    soup = BeautifulSoup(html, "lxml")
    og = soup.find("meta", property="og:title")
    title = (og.get("content") if og else "") or (soup.title.get_text(strip=True) if soup.title else "")
    title = re.sub(r"\s*-\s*Yahoo News Singapore\s*$", "", title).strip()
    body = soup.find("div", class_=lambda c: c and "caas-body" in c) or soup.find("article")
    nodes = body.find_all("p") if body else soup.find_all("p")
    return title, " ".join(p.get_text(strip=True) for p in nodes)[:_CONTENT_LIMIT]


def scrape() -> list[dict]:
    results: list[dict] = []

    with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True) as client:
        html = _fetch(client, _LISTING_URL)
        if not html:
            # Raise instead of returning [] — a dead source must not look
            # like "no Yishun news" (see scrapers.raise_scrape_failure).
            raise ScraperError(f"{SOURCE_NAME}: listing fetch failed")

        listing = _parse_listing(html)
        if not listing:
            # Zero article links means the layout changed, not a quiet day —
            # the listing always carries ~50. Same reason as above.
            raise ScraperError(f"{SOURCE_NAME}: listing parsed to 0 article links")
        logger.debug("Yahoo: %d candidate links", len(listing))

        for url, anchor_text in listing.items():
            if not content_matches_keywords(anchor_text):
                continue

            time.sleep(_DELAY)
            page = _fetch(client, url)
            if not page:
                result = fetch_with_fallback(url)
                page = result.html.encode("utf-8") if result and result.html else None
            title, content = _parse_article(page) if page else ("", "")
            title = title or anchor_text.strip()

            # Listing carries no date; resolve it from the article's JSON-LD
            # datePublished (a dateless candidate bypasses the watermark — QA H3).
            results.append({
                "title":        title,
                "content":      content or title,
                "url":          url,
                "source_name":  SOURCE_NAME,
                "source_type":  SOURCE_TYPE,
                "published_at": resolve_published_at(url),
            })

    logger.info("Yahoo: %d Yishun items", len(results))
    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    items = scrape()
    print(f"\nYahoo News SG — {len(items)} Yishun item(s) found.")
    if items:
        print(json.dumps(items[0], indent=2, ensure_ascii=False, default=str))
    sys.exit(0)
