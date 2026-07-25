# claude-skill-web-search

Workspace that produced **`region-web-search`**, a Claude Code skill for
region-correct web search returning raw, citable results.

**Built:** 2026-07-25. **Status:** working. The skill lives at
`~/.claude/skills/region-web-search/` (this folder is just the workspace).

## Problem (verified against the live tool schemas)

- Built-in `WebSearch` description ends with **"US-only."** — non-US/Swedish
  results don't surface.
- Both `WebSearch` and `WebFetch` return **a paraphrase from a small fast
  model**, not raw results — a hallucination risk when relayed as fact.

## What was built

A single skill, `region-web-search`, that runs `search.py` and returns raw
`{title, url, snippet}` results. Region-configurable (`--region cc-ll`,
default `se-sv`). One interface, three interchangeable backends selected by
env var so every option stays open:

| Backend | Setup | Robustness |
|---|---|---|
| DuckDuckGo (default) | none, no key, no server | Occasional queries only — rate-limits the IP under load |
| SearXNG | self-host, set `SEARXNG_URL` | Robust; server-side engine rotation, no per-IP block |
| Brave | free key in `BRAVE_API_KEY` | Hosted API, external dependency |

`--backend auto` prefers SearXNG > Brave > DuckDuckGo based on what's configured.

## Empirical findings (observed on this machine)

- DuckDuckGo HTML endpoint with `kl=se-sv` **returns genuine Swedish results**
  keyless (bast-i-test.se, konsumentguiden.se, test.se, amazon.se).
- After ~6–8 rapid requests DDG serves an anti-bot **"anomaly"** page and
  returns zero results for *all* queries from the IP until it clears (minutes).
  The skill detects this and reports it precisely.
- Inference (not yet tested here): SearXNG avoids that block by querying
  upstream engines server-side. Standing it up is the robustness upgrade path.

## Open next steps

- [ ] Stand up SearXNG (Docker; candidate host `nuc-media`), enable the JSON
      API (`json` in `search.formats`), set `SEARXNG_URL`, and confirm
      `--backend auto` returns Swedish results under repeated queries.
