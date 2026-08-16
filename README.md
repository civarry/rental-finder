# rental-finder

A CLI tool that scores, ranks, and compares rental listings scraped from 591.com.tw (Taiwan's main rental site), built for non-Mandarin speakers who find the site's listings hard to parse and compare.

591.com.tw doesn't offer a public API and its listing pages are in Traditional Chinese, so this tool is designed to be driven by an LLM agent (originally Claude, via WebFetch): the agent fetches and translates a listing page, feeds the structured fields into this tool via `add`, and the tool takes care of scoring, ranking, and reporting so the comparison logic doesn't have to be redone by hand for every listing.

## What it does

- **Translates** common Traditional Chinese amenity, district, and building-type terms into English (`ZH_AMENITIES`, `ZH_DISTRICTS`, `ZH_BUILDING` maps).
- **Scores listings** on a weighted 100-point scale across price, size, location, MRT proximity, and cost-per-ping value, with configurable weights.
- **Applies bonuses and penalties** — direct-owner listings (no agent fee), flexible short leases, utilities included, cooking allowed, and hard filters like over-budget or gender-restriction mismatches.
- **Generates a readable comparison report** — a ranked summary table plus a detailed card per listing with rent, effective monthly cost (including management fees), size in both ping and sqm, MRT distance, deposit, and a breakdown of why each listing scored the way it did.

## Usage

```
python rental_finder.py add --data '{"id": "123", "price": 10000, "size_ping": 5, "district": "Da'an", ...}'
python rental_finder.py analyze --budget 13000 --must-cook --prefer-district "Da'an"
python rental_finder.py analyze --json
python rental_finder.py show 20953594
python rental_finder.py prefs
```

Listings persist to `listings.json` and scoring preferences to `preferences.json`, both created automatically on first use.

## Stack

Plain Python (`argparse`, `dataclasses`, `json`) with no external dependencies for the core tool. `requests` and `beautifulsoup4` are listed for optional fetching/parsing helpers.
