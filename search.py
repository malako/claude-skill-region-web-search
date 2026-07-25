#!/usr/bin/env python3
"""Region-correct web search returning raw, attributable results.

Three interchangeable backends behind one interface. Pick with --backend, or
let it auto-select: SearXNG if searxng_url is set, else Brave if a key is set,
else DuckDuckGo (no key, no server, works out of the box).

Output is raw results (title + url + snippet + engine) as JSON or text — never
a model-written summary. The caller cites these directly.

Region is given as "cc-ll" (country-language), e.g. se-sv (Sweden/Swedish),
no-nb (Norway), de-de, uk-en, us-en. Default: se-sv.

Shopping: `--shopping` biases toward Swedish retailers/aggregators via a
site:-filter (the skill's #1 use case — product/price/stock). `--site DOMAIN`
restricts to specific domains. On zero hits the query is auto-retried once with
the last term dropped, and diagnostics (which engines failed) are printed.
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

# Swedish retailers/aggregators for --shopping. Prisjakt aggregates most stores;
# amazon.se/blocket cover new+used. Edit to taste — keep the list short so the
# site:-filter doesn't overrun engine query limits.
SHOPPING_SITES = [
    "prisjakt.nu", "amazon.se", "blocket.se", "dustin.se",
    "kjell.com", "netonnet.se", "webhallen.com", "elgiganten.se",
]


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


def apply_site_filter(query, shopping, sites):
    """Wrap the query with a `(site:a OR site:b ...)` clause if asked."""
    domains = list(SHOPPING_SITES) if shopping else []
    domains += list(sites or [])
    if not domains:
        return query
    clause = " OR ".join(f"site:{d}" for d in dict.fromkeys(domains))  # dedupe, keep order
    return f"{query} ({clause})"


# --- backends -------------------------------------------------------------
# Each backend returns (results, meta). meta: {instance, engines, unresponsive}.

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
            "search, configure searxng_url (self-hosted, no key) or a Brave key.")
    soup = BeautifulSoup(html, "html.parser")
    results = []
    for res in soup.select(".result"):
        a = res.select_one(".result__a")
        if not a:
            continue
        href = a.get("href", "")
        m = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg")
        url = m[0] if m else href
        if "duckduckgo.com/y.js" in href or "ad_domain" in href:  # skip ads
            continue
        sn = res.select_one(".result__snippet")
        results.append({
            "title": a.get_text(" ", strip=True),
            "url": url,
            "snippet": sn.get_text(" ", strip=True) if sn else "",
            "engine": "duckduckgo",
        })
        if len(results) >= count:
            break
    if not results:
        # For a scrape, zero almost always means a soft block, not "no hits".
        raise SearchError(
            "duckduckgo returned no parseable results — likely rate-limited or "
            "markup changed. Retry, or configure searxng_url / a Brave key.")
    return results, {"instance": "duckduckgo/html", "engines": ["duckduckgo"],
                     "unresponsive": []}


def backend_searxng(query, region, count, language):
    """Self-hosted SearXNG JSON API. Tries searxng_url, then searxng_url_fallback."""
    bases = [u for u in (cfg("searxng_url", env="SEARXNG_URL"),
                         cfg("searxng_url_fallback", env="SEARXNG_URL_FALLBACK")) if u]
    if not bases:
        raise SearchError("searxng backend needs a URL — set SEARXNG_URL or "
                          "searxng_url in config.json (e.g. http://host:8080)")
    params = urllib.parse.urlencode({"q": query, "format": "json", "language": language})
    errors = []
    for base in bases:
        try:
            raw = _get(f"{base.rstrip('/')}/search?{params}")
        except SearchError as e:
            errors.append(str(e))
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            errors.append(f"{base}: non-JSON response — enable 'json' in "
                          "search.formats in settings.yml")
            continue
        results = [{"title": r.get("title", ""), "url": r.get("url", ""),
                    "snippet": r.get("content", ""), "engine": r.get("engine", "")}
                   for r in payload.get("results", [])][:count]
        # Zero results is a valid outcome for a structured API — return empty.
        return results, {
            "instance": base,
            "engines": sorted({r["engine"] for r in results if r["engine"]}),
            "unresponsive": payload.get("unresponsive_engines", []),
        }
    # Every instance failed to respond — explicit failure (no cross-backend cascade).
    raise SearchError("all SearXNG instances failed: " + " | ".join(errors))


def backend_brave(query, region, count, language):
    """Brave Search API. Key from BRAVE_API_KEY env or config.json."""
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
    results = [{"title": r.get("title", ""), "url": r.get("url", ""),
                "snippet": r.get("description", ""), "engine": "brave"}
               for r in payload.get("web", {}).get("results", [])][:count]
    return results, {"instance": "brave/api", "engines": ["brave"], "unresponsive": []}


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
    ap.add_argument("--shopping", action="store_true",
                    help="bias toward Swedish retailers/aggregators (product/price/stock)")
    ap.add_argument("--site", default="",
                    help="restrict to domain(s), comma-separated (e.g. prisjakt.nu,amazon.se)")
    ap.add_argument("--format", choices=["json", "text"], default="text")
    args = ap.parse_args(argv)

    backend = auto_backend() if args.backend == "auto" else args.backend
    _, ll = parse_region(args.region)
    language = args.language or ll
    sites = [s.strip() for s in args.site.split(",") if s.strip()]

    def search(user_query):
        eff = apply_site_filter(user_query, args.shopping, sites)
        results, meta = BACKENDS[backend](eff, args.region, args.count, language)
        meta["effective_query"] = eff
        return results, meta

    try:
        results, meta = search(args.query)
        relaxed_to = None
        # Relaxed-retry: on zero hits, drop the last term and try once more.
        terms = args.query.split()
        if not results and len(terms) > 2:
            shorter = " ".join(terms[:-1])
            r2, m2 = search(shorter)
            if r2:
                results, meta, relaxed_to = r2, m2, shorter
    except SearchError as e:
        print(f"error [{backend}]: {e}", file=sys.stderr)
        return 2

    # Diagnostics on zero results — never leave the caller guessing (stderr).
    if not results:
        bits = ["0 results."]
        ur = meta.get("unresponsive") or []
        if ur:
            bits.append("Unresponsive engines: "
                        + ", ".join(f"{e} ({why})" for e, why in ur) + ".")
        eng = meta.get("engines") or []
        if eng:
            bits.append("Responded: " + ", ".join(eng) + ".")
        bits.append("Try broader terms"
                    + (" or drop --shopping/--site filters." if (args.shopping or sites) else "."))
        print(f"note [{backend}]: {' '.join(bits)}", file=sys.stderr)

    if args.format == "json":
        out = {"query": args.query, "region": args.region, "backend": backend,
               "instance": meta.get("instance"),
               "effective_query": meta.get("effective_query"),
               "unresponsive_engines": meta.get("unresponsive", []),
               "results": results}
        if relaxed_to:
            out["relaxed_to"] = relaxed_to
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        head = (f"# {len(results)} results — backend={backend} "
                f"instance={meta.get('instance')} region={args.region}")
        if relaxed_to:
            head += f'\n# (no hits for full query — relaxed to: "{relaxed_to}")'
        print(head + "\n")
        for i, r in enumerate(results, 1):
            eng = f"  [{r['engine']}]" if r.get("engine") else ""
            print(f"{i}. {r['title']}\n   {r['url']}{eng}\n   {r['snippet']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
