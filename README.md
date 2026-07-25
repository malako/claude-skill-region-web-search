# claude-skill-region-web-search

A [Claude Code](https://claude.com/claude-code) skill for **region-correct web
search that returns raw, citable results** — for when the built-in `WebSearch`
tool is the wrong tool for the job.

## What it does

Claude Code's built-in `WebSearch` is **US-only**, so non-US queries (Swedish
retailers, local prices, stock, services) don't surface or rank correctly. And
both `WebSearch` and `WebFetch` return a **paraphrase written by a small fast
model**, not the actual results — a hallucination risk when relayed as fact.

This skill fixes both. It runs `search.py`, which returns raw
`{title, url, snippet}` results you can cite directly, with a configurable
region (default `se-sv`, Sweden/Swedish). One interface, three interchangeable
backends:

| Backend | Setup | Region | Notes |
|---|---|---|---|
| **SearXNG** (default) | self-host (Docker) | `language` param | **Robust.** Aggregates upstream engines server-side, so no per-IP block. No API key. |
| DuckDuckGo | none | `kl` param | Keyless fallback, zero setup — but rate-limits the IP after a burst. Occasional use only. |
| Brave | free API key | `country` param | Hosted API, no server to run. |

`--backend auto` (the default) prefers **SearXNG → Brave → DuckDuckGo** based on
what's configured.

## Install

```bash
git clone git@github.com:malako/claude-skill-region-web-search.git
cd claude-skill-region-web-search
ln -s "$(pwd)" ~/.claude/skills/region-web-search
```

Only Python 3 + `beautifulsoup4` are needed for the DuckDuckGo backend. For the
default SearXNG backend, bring up the bundled container:

```bash
cp searxng/settings.yml.example searxng/config/settings.yml
# set secret_key in that file to: openssl rand -hex 32
cd searxng && docker compose up -d
```

Then point the skill at it (already the default): `searxng_url` in `config.json`.

## Usage

```bash
python3 search.py "QUERY" [--region cc-ll] [--backend auto|searxng|duckduckgo|brave] \
                          [--count N] [--shopping] [--site a.com,b.com] [--format text|json]
```

```bash
# product/price/stock — bias toward Swedish retailers & Prisjakt
python3 search.py "netgear gs108tv2" --shopping --count 6

# restrict to specific sites
python3 search.py "iphone 15 pris" --site prisjakt.nu,amazon.se

# general Swedish search, machine-readable
python3 search.py "TP-Link TL-POE170S köp" --format json

# a different region
python3 search.py "beste wärmepumpe" --region de-de
```

**Use `--shopping` for product/price/stock queries** — plain search returns
forums and spec pages, not listings.

Output (`--format json`): `{query, region, backend, instance, unresponsive_engines,
results:[{title, url, snippet, engine}]}` (plus `relaxed_to` if relaxed). A query
with no hits returns an empty `results` list and exit 0 — not an error; a `note:`
line on stderr reports which engines were unresponsive.

## Configuration

Settings live in `config.json`. Resolution order: **environment variable >
`config.json` > built-in default**. Keys: `searxng_url`, `searxng_url_fallback`
(backup instance, tried on failure before erroring), `brave_api_key`,
`default_region`, `default_backend`.

To move the SearXNG host, change the one `searxng_url` line — nothing else. For
a one-off override without editing the file: `SEARXNG_URL=http://host:8080`.

The real `searxng/config/settings.yml` holds a `secret_key` and is gitignored;
`settings.yml.example` is the template.

## Robustness note

SearXNG aggregates free public engines, so it's far more resilient than scraping
one engine directly (10+ rapid queries are no problem where direct DuckDuckGo
locks out after ~6–8). But it's not infinite: under *sustained heavy* load the
upstream engines (Google, Brave, Startpage, DuckDuckGo) can each rate-limit your
instance, producing transient `0 results`. When that happens the stderr `note:`
lists the unresponsive engines. Recovery is automatic but the cooldown varies —
minutes under light load, but observed to exceed several minutes after a heavy
burst (Google/Brave limits can be long). Treat the default engine set as
adequate for **occasional** use, not sustained/automated querying.

To raise the ceiling: enable more/diverse engines in `settings.yml`, run the
instance on a stable-IP host, and add a `searxng_url_fallback` pointing at a
second instance.

## License

MIT — see [LICENSE](LICENSE).
