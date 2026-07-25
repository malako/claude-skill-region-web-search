#!/usr/bin/env python3
"""Region-correct web search returning raw, attributable results.

Three interchangeable backends behind one interface. Pick with --backend, or
let it auto-select: SearXNG if SEARXNG_URL is set, else Brave if BRAVE_API_KEY
is set, else DuckDuckGo (no key, no server, works out of the box).

Output is raw results (title + url + snippet) as JSON or text — never a
model-written summary. The caller cites these directly.

Region is given as "cc-ll" (country-language), e.g. se-sv (Sweden/Swedish),
no-nb (Norway), de-de, uk-en, us-en. Default: se-sv.
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request


class SearchError(RuntimeError):
    pass


# --- configuration --------------------------------------------------------
# Settings resolve in this order: environment variable > config.json > default.
# config.json lives next to this script (in the skill home). When the SearXNG
# host moves (localhost -> NUC -> Proxmox), edit the one line in config.json;
# no code change. Point REGION_SEARCH_CONFIG elsewhere to use a different file.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("REGION_SEARCH_CONFIG") or os.path.join(SCRIPT_DIR, "config.json")


def load_config():
    """Read config.json (or REGION_SEARCH_CONFIG). Never raises — missing/bad = {}."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


CONFIG = load_config()


def cfg(key, env=None, default=None):
    """Resolve one setting: env var wins, then config.json, then default."""
    if env and os.environ.get(env):
        return os.environ[env]
    val = CONFIG.get(key)
    if val not in (None, ""):
        return val
    return default


UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _get(url, data=None, headers=None, timeout=20):
    req = urllib.request.Request(
        url, data=data, headers={"User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001 - surface any transport error uniformly
        raise SearchError(f"request to {urllib.parse.urlparse(url).netloc} failed: {e}")


def parse_region(region):
    """'se-sv' -> ('SE', 'sv'). Tolerates a bare country or language."""
    parts = region.lower().split("-")
    if len(parts) == 2:
        cc, ll = parts
    elif len(parts) == 1:
        cc = ll = parts[0]
    else:
        raise SearchError(f"bad --region {region!r}; use cc-ll like se-sv")
    return cc.upper(), ll


# --- backends -------------------------------------------------------------

def backend_duckduckgo(query, region, count, language):
    """Keyless. Scrapes the HTML endpoint; region via DDG's `kl` param."""
    try:
        from bs4 import BeautifulSoup  # system package, verified present
    except ImportError:
        raise SearchError("duckduckgo backend needs python3-bs4 (BeautifulSoup)")
    data = urllib.parse.urlencode({"q": query, "kl": region}).encode()
    html = _get("https://html.duckduckgo.com/html/", data=data)
    if "anomaly" in html.lower() and "result__a" not in html:
        raise SearchError(
            "DuckDuckGo is rate-limiting this IP (anti-bot 'anomaly' page). "
            "It clears on its own after a few minutes. For robust/high-volume "
            "search, configure SEARXNG_URL (self-hosted, no key) or BRAVE_API_KEY.")
    soup = BeautifulSoup(html, "html.parser")
    results = []
    for res in soup.select(".result"):
        a = res.select_one(".result__a")
        if not a:
            continue
        href = a.get("href", "")
        # DDG wraps real URLs in a redirect; unwrap the uddg= param.
        m = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg")
        url = m[0] if m else href
        # Skip sponsored rows (ad_domain / y.js redirects).
        if "duckduckgo.com/y.js" in href or "ad_domain" in href:
            continue
        sn = res.select_one(".result__snippet")
        results.append({
            "title": a.get_text(" ", strip=True),
            "url": url,
            "snippet": sn.get_text(" ", strip=True) if sn else "",
        })
        if len(results) >= count:
            break
    if not results:
        raise SearchError(
            "duckduckgo returned no parseable results — likely rate-limited or "
            "markup changed. Retry, or configure SEARXNG_URL / BRAVE_API_KEY.")
    return results


def backend_searxng(query, region, count, language):
    """Self-hosted SearXNG JSON API. URL from SEARXNG_URL env or config.json."""
    base = cfg("searxng_url", env="SEARXNG_URL")
    if not base:
        raise SearchError("searxng backend needs a URL — set SEARXNG_URL or "
                          "searxng_url in config.json (e.g. http://host:8080)")
    params = urllib.parse.urlencode({
        "q": query, "format": "json", "language": language,
    })
    raw = _get(f"{base.rstrip('/')}/search?{params}")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise SearchError(
            "searxng did not return JSON — enable it by adding 'json' to "
            "search.formats in settings.yml")
    # Zero results is a valid outcome for a structured API — return empty,
    # don't error. (A real failure raises earlier: transport error or non-JSON.)
    return [{"title": r.get("title", ""), "url": r.get("url", ""),
             "snippet": r.get("content", "")}
            for r in payload.get("results", [])][:count]


def backend_brave(query, region, count, language):
    """Brave Search API. Key from BRAVE_API_KEY env or config.json. `country` drives region."""
    key = cfg("brave_api_key", env="BRAVE_API_KEY")
    if not key:
        raise SearchError("brave backend needs a key — set BRAVE_API_KEY or "
                          "brave_api_key in config.json")
    cc, _ = parse_region(region)
    params = urllib.parse.urlencode({
        "q": query, "country": cc, "count": count, "search_lang": language,
    })
    raw = _get("https://api.search.brave.com/res/v1/web/search?" + params,
               headers={"Accept": "application/json",
                        "X-Subscription-Token": key})
    payload = json.loads(raw)
    # Zero results is a valid outcome for a structured API — return empty.
    return [{"title": r.get("title", ""), "url": r.get("url", ""),
             "snippet": r.get("description", "")}
            for r in payload.get("web", {}).get("results", [])][:count]


BACKENDS = {
    "duckduckgo": backend_duckduckgo,
    "searxng": backend_searxng,
    "brave": backend_brave,
}


def auto_backend():
    if cfg("searxng_url", env="SEARXNG_URL"):
        return "searxng"
    if cfg("brave_api_key", env="BRAVE_API_KEY"):
        return "brave"
    return "duckduckgo"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", help="search query")
    ap.add_argument("--region", default=cfg("default_region", default="se-sv"),
                    help="cc-ll, default se-sv (Sweden/Swedish)")
    ap.add_argument("--backend", choices=list(BACKENDS) + ["auto"],
                    default=cfg("default_backend", default="auto"))
    ap.add_argument("--count", type=int, default=8)
    ap.add_argument("--language", default=None,
                    help="override language code sent to searxng/brave "
                         "(default: derived from --region)")
    ap.add_argument("--format", choices=["json", "text"], default="text")
    args = ap.parse_args(argv)

    backend = auto_backend() if args.backend == "auto" else args.backend
    _, ll = parse_region(args.region)
    language = args.language or ll

    try:
        results = BACKENDS[backend](args.query, args.region, args.count, language)
    except SearchError as e:
        print(f"error [{backend}]: {e}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps({"query": args.query, "region": args.region,
                          "backend": backend, "results": results},
                         ensure_ascii=False, indent=2))
    else:
        print(f"# {len(results)} results — backend={backend} region={args.region}\n")
        for i, r in enumerate(results, 1):
            print(f"{i}. {r['title']}\n   {r['url']}\n   {r['snippet']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
