---
name: region-web-search
description: Region-correct web search that returns raw, attributable results (title + URL + snippet), for when the built-in WebSearch tool is wrong for the job. Use it (1) whenever a query is region-specific and non-US — Swedish/Nordic/European products, local retailers, prices, stock, services (amazon.se, prisjakt, blocket, local shops) — because the built-in WebSearch is US-only and will miss or mis-rank them; and (2) whenever you need the actual result list to cite rather than a model-written summary, since both WebSearch and WebFetch hand back a paraphrase from a small fast model. Defaults to Sweden (region se-sv) and needs no API key or server out of the box (DuckDuckGo backend). Optional backends SearXNG (self-hosted, no key, robust) and Brave (API key) switch in via env vars with no change to how you call it.
---

# Region Web Search

Region-configurable search returning **raw results you can cite**, not a
summary. Fixes two gaps in the built-in tools: `WebSearch` is **US-only**
(non-US/Swedish results don't surface), and both `WebSearch`/`WebFetch`
return a **paraphrase from a small fast model** (hallucination risk when
relayed as fact).

## When to use

- Any **non-US, region-specific** query: Swedish/Nordic/EU products,
  retailers, prices, stock, local services (amazon.se, Prisjakt, Blocket,
  Elgiganten, local shops). The built-in `WebSearch` will miss or mis-rank
  these.
- Any time you need the **actual result list to attribute**, not a summary.

Prefer this over `WebSearch` for those cases. For plain US/English factual
queries the built-in `WebSearch` is fine.

## How to run

```bash
python3 ~/.claude/skills/region-web-search/search.py "QUERY" [options]
```

Options:
- `--region cc-ll` — country-language, default `se-sv` (Sweden/Swedish).
  Examples: `no-nb`, `dk-da`, `de-de`, `uk-en`, `us-en`.
- `--backend duckduckgo|searxng|brave|auto` — default `auto` (see below).
- `--count N` — max results, default 8.
- `--format text|json` — `text` (default) for reading, `json` for piping.
- `--language xx` — override the language code sent to searxng/brave
  (default: derived from `--region`).

Example:
```bash
python3 ~/.claude/skills/region-web-search/search.py \
  "bäst i test luftvärmepump" --region se-sv --count 6
```

## Backends (all doors open — same command, swap via env)

`--backend auto` picks the best available: **SearXNG** if `SEARXNG_URL` is
set, else **Brave** if `BRAVE_API_KEY` is set, else **DuckDuckGo**.

| Backend | Setup | Region | Notes |
|---|---|---|---|
| `duckduckgo` | none | `kl` param | **Default, zero setup, no key.** Scrapes the HTML endpoint — rate-limits this IP after a burst (serves an anti-bot "anomaly" page); clears in a few minutes. Fine for occasional queries, **not** robust under load. |
| `searxng` | self-host; set `searxng_url` | `language` param | **Default here — robust.** Queries upstream engines server-side, so no per-IP scraping block. Enable the JSON API: add `json` to `search.formats` in `settings.yml`. |
| `brave` | free-tier key in `brave_api_key` | `country` param | Hosted API, no server to run. External dependency + key. |

### Configuration — `config.json`

Settings live in `config.json` in the skill home (next to `search.py`).
Resolution order for every setting: **environment variable > config.json >
built-in default**. Keys: `searxng_url`, `brave_api_key`, `default_region`,
`default_backend`.

```json
{ "searxng_url": "http://localhost:8080", "default_backend": "auto" }
```

**To move the SearXNG host** (localhost → NUC → Proxmox), change the one
`searxng_url` line in `config.json` — nothing else. For a one-off override
without editing the file, set the env var: `SEARXNG_URL="http://host:8080"`.

The SearXNG container is defined in `searxng/docker-compose.yml` in the skill
home (`docker compose up -d`).

## Output

`--format json` emits `{query, region, backend, results:[{title,url,snippet}]}`.
Cite `url` values directly; do not paraphrase and present as fact.

## Failure handling

The script exits non-zero with a specific message on failure. If DuckDuckGo
reports the anti-bot "anomaly" page, either wait a few minutes or configure
`SEARXNG_URL`/`BRAVE_API_KEY` and rerun with `--backend auto`.
