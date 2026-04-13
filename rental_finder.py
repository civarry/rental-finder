#!/usr/bin/env python3
"""
rental_finder.py - 591.com.tw rental listing comparison tool

A CLI tool that scores, ranks, and compares Taiwanese rental listings
for non-Mandarin speakers. Designed to be used by Claude as an agentic
tool: Claude fetches listings via WebFetch, populates listings.json,
then runs this tool to analyze and compare.

Usage:
    python rental_finder.py analyze
    python rental_finder.py analyze --budget 13000 --must-cook
    python rental_finder.py analyze --prefer-district "Da'an" --prefer-district "Xinyi"
    python rental_finder.py analyze --json
    python rental_finder.py add --data '{"id": "123", "price": 10000, ...}'
    python rental_finder.py show 20953594
    python rental_finder.py prefs
"""

import argparse
import json
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional


# ============================================================
# Translation Maps (Traditional Chinese -> English)
# ============================================================

ZH_AMENITIES = {
    "冰箱": "Refrigerator", "洗衣機": "Washing machine", "電視": "TV",
    "冷氣": "Air conditioning", "熱水器": "Water heater", "床": "Bed",
    "衣櫃": "Wardrobe", "第四台": "Cable TV", "網路": "Internet",
    "天然瓦斯": "Natural gas", "沙發": "Sofa", "桌椅": "Desk & chairs",
    "陽台": "Balcony", "電梯": "Elevator", "車位": "Parking",
    "廚房": "Kitchen", "對講機": "Intercom", "保全": "Security",
    "管理員": "Building manager", "烘衣機": "Dryer", "微波爐": "Microwave",
}

ZH_DISTRICTS = {
    "文山區": "Wenshan", "大安區": "Da'an", "信義區": "Xinyi",
    "松山區": "Songshan", "中山區": "Zhongshan", "中正區": "Zhongzheng",
    "萬華區": "Wanhua", "大同區": "Datong", "南港區": "Nangang",
    "內湖區": "Neihu", "士林區": "Shilin", "北投區": "Beitou",
    "永和區": "Yonghe", "中和區": "Zhonghe", "新店區": "Xindian",
    "板橋區": "Banqiao", "三重區": "Sanchong", "蘆洲區": "Luzhou",
}

ZH_BUILDING = {
    "公寓": "Walk-up apartment", "電梯大樓": "Elevator building",
    "透天厝": "Townhouse", "套房": "Studio suite", "雅房": "Shared room",
    "獨立套房": "Independent suite", "分租套房": "Shared suite",
}


# ============================================================
# Data Model
# ============================================================

@dataclass
class Listing:
    id: str
    url: str
    price: int                          # NT$/month base rent
    size_ping: float                    # 1 ping = 3.306 sqm
    district: str                       # English district name
    address: str                        # Transliterated or original
    floor: str                          # e.g. "3F/4F"
    building_type: str                  # English
    amenities: list                     # English list
    deposit_months: int = 2
    min_lease_months: int = 12
    allows_cooking: bool = False
    allows_pets: bool = False
    gender_restriction: str = "any"     # "any", "male_only", "female_only"
    nearest_mrt: str = ""
    mrt_distance_m: int = 0             # 0 = unknown
    included_in_rent: list = field(default_factory=list)   # e.g. ["water", "internet"]
    extra_fees: dict = field(default_factory=dict)          # e.g. {"management": 500}
    is_direct_owner: bool = False
    notes: list = field(default_factory=list)
    # Computed fields
    effective_monthly_cost: int = 0
    score: float = 0.0
    score_breakdown: dict = field(default_factory=dict)


# ============================================================
# Scoring Engine
# ============================================================

DEFAULT_PREFERENCES = {
    "max_budget": 15000,
    "min_expected_price": 8000,
    "min_size_ping": 3,
    "max_expected_size_ping": 10,
    "preferred_districts": [],
    "max_mrt_distance_m": 1000,
    "prefer_cooking": False,
    "must_allow_cooking": False,
    "gender": "any",
    "weights": {
        "price": 0.30,
        "size": 0.20,
        "location": 0.15,
        "mrt": 0.15,
        "value": 0.20,
    },
}


class Scorer:
    """Weighted multi-criteria scorer for rental listings."""

    def __init__(self, prefs: dict):
        self.p = {**DEFAULT_PREFERENCES, **prefs}
        self.w = {**DEFAULT_PREFERENCES["weights"], **prefs.get("weights", {})}

    def _norm(self, val, lo, hi):
        if hi == lo:
            return 50.0
        return max(0.0, min(100.0, (val - lo) / (hi - lo) * 100))

    def score(self, listing: Listing) -> float:
        bd = {}
        budget = self.p["max_budget"]
        floor_price = self.p["min_expected_price"]

        # --- Price (lower = better) ---
        bd["price"] = self._norm(budget - listing.effective_monthly_cost,
                                 0, budget - floor_price)

        # --- Size (bigger = better) ---
        bd["size"] = self._norm(listing.size_ping,
                                self.p["min_size_ping"],
                                self.p["max_expected_size_ping"])

        # --- Location ---
        preferred = self.p.get("preferred_districts", [])
        if not preferred:
            bd["location"] = 60.0  # neutral when no preference set
        elif listing.district in preferred:
            bd["location"] = 100.0
        else:
            bd["location"] = 40.0

        # --- MRT proximity (closer = better) ---
        max_d = self.p["max_mrt_distance_m"]
        if listing.mrt_distance_m > 0:
            bd["mrt"] = self._norm(max_d - listing.mrt_distance_m, 0, max_d)
        else:
            bd["mrt"] = 40.0  # unknown, slight penalty

        # --- Value per ping (lower cost/ping = better) ---
        if listing.size_ping > 0:
            cpp = listing.effective_monthly_cost / listing.size_ping
            bd["value"] = self._norm(3000 - cpp, 0, 1500)
        else:
            bd["value"] = 0.0

        # --- Weighted base score ---
        base = sum(bd[k] * self.w.get(k, 0) for k in
                   ["price", "size", "location", "mrt", "value"])

        # --- Bonuses ---
        bonus = 0.0
        reasons = []
        if listing.allows_cooking and self.p.get("prefer_cooking"):
            bonus += 12
            reasons.append("+12 cooking allowed")
        if listing.is_direct_owner:
            bonus += 8
            reasons.append("+8 direct owner (no agent fee)")
        if listing.min_lease_months <= 6:
            bonus += 4
            reasons.append("+4 flexible lease")
        incl_lower = [x.lower() for x in listing.included_in_rent]
        if "internet" in incl_lower:
            bonus += 2
            reasons.append("+2 internet included")
        if "water" in incl_lower:
            bonus += 2
            reasons.append("+2 water included")
        bd["bonus"] = bonus
        bd["bonus_reasons"] = reasons

        # --- Penalties ---
        penalty = 0.0
        pen_reasons = []
        if listing.effective_monthly_cost > budget:
            penalty += 30
            pen_reasons.append("-30 over budget")
        gender = self.p.get("gender", "any")
        if listing.gender_restriction != "any" and gender != "any":
            if listing.gender_restriction != gender:
                penalty += 100
                pen_reasons.append("-100 gender restriction mismatch")
        if self.p.get("must_allow_cooking") and not listing.allows_cooking:
            penalty += 40
            pen_reasons.append("-40 no cooking (dealbreaker)")
        bd["penalty"] = penalty
        bd["penalty_reasons"] = pen_reasons

        final = max(0.0, min(100.0, base + bonus - penalty))
        listing.score = round(final, 1)
        listing.score_breakdown = {
            k: (round(v, 1) if isinstance(v, float) else v)
            for k, v in bd.items()
        }
        return final


# ============================================================
# Reporter
# ============================================================

class Reporter:
    """Generates human-readable comparison reports."""

    @staticmethod
    def divider(char="=", width=72):
        return char * width

    def generate(self, listings: list, prefs: dict) -> str:
        ranked = sorted(listings, key=lambda x: x.score, reverse=True)
        lines = []

        # Header
        lines.append(self.divider())
        lines.append("  591 RENTAL COMPARISON REPORT")
        lines.append(self.divider())
        lines.append("")

        # Summary table
        hdr = f"{'#':<4} {'ID':<12} {'District':<12} {'Rent':>8} {'Total':>8} {'Size':>5} {'NT$/p':>7} {'MRT':>8} {'Score':>6}"
        lines.append(hdr)
        lines.append(self.divider("-"))
        for i, l in enumerate(ranked, 1):
            mrt = f"{l.mrt_distance_m}m" if l.mrt_distance_m > 0 else "?"
            cpp = f"{l.effective_monthly_cost / l.size_ping:,.0f}" if l.size_ping else "?"
            marker = " <-- BEST" if i == 1 else ""
            lines.append(
                f"#{i:<3} {l.id:<12} {l.district:<12} "
                f"{l.price:>7,} {l.effective_monthly_cost:>7,} "
                f"{l.size_ping:>4.0f}p {cpp:>7} {mrt:>8} "
                f"{l.score:>5.1f}{marker}"
            )
        lines.append("")

        # Detail cards
        for i, l in enumerate(ranked, 1):
            lines.append(self.divider("-"))
            lines.append(f"  #{i}  {l.id}  |  {l.district}  |  Score: {l.score}/100")
            lines.append(self.divider("-"))
            lines.append(f"  URL:       {l.url}")
            lines.append(f"  Rent:      NT${l.price:,}/mo")
            extra = []
            if l.extra_fees:
                extra = [f"{k} NT${v}" for k, v in l.extra_fees.items()]
            lines.append(f"  Eff. cost: NT${l.effective_monthly_cost:,}/mo"
                         + (f"  ({', '.join(extra)})" if extra else ""))
            sqm = l.size_ping * 3.306
            lines.append(f"  Size:      {l.size_ping} ping (~{sqm:.0f} sqm)")
            if l.size_ping > 0:
                lines.append(f"  Value:     NT${l.effective_monthly_cost / l.size_ping:,.0f}/ping")
            lines.append(f"  Floor:     {l.floor}")
            lines.append(f"  Type:      {l.building_type}")
            if l.nearest_mrt:
                lines.append(f"  MRT:       {l.nearest_mrt} ({l.mrt_distance_m}m)")
            lines.append(f"  Deposit:   {l.deposit_months} months (NT${l.price * l.deposit_months:,})")
            lines.append(f"  Lease min: {l.min_lease_months} months")
            lines.append(f"  Cooking:   {'YES' if l.allows_cooking else 'No'}")
            lines.append(f"  Pets:      {'Yes' if l.allows_pets else 'No'}")
            lines.append(f"  Gender:    {l.gender_restriction.replace('_', ' ')}")
            lines.append(f"  Landlord:  {'Direct owner (no agent fee!)' if l.is_direct_owner else 'Agent (service fee ~0.5 mo)'}")
            if l.included_in_rent:
                lines.append(f"  Included:  {', '.join(l.included_in_rent)}")
            if l.amenities:
                lines.append(f"  Amenities: {', '.join(l.amenities)}")
            if l.notes:
                for n in l.notes:
                    lines.append(f"  Note:      {n}")
            # Score breakdown
            bd = l.score_breakdown
            sub = {k: bd[k] for k in ["price", "size", "location", "mrt", "value"] if k in bd}
            lines.append(f"  Breakdown: {sub}")
            if bd.get("bonus_reasons"):
                lines.append(f"  Bonuses:   {'; '.join(bd['bonus_reasons'])}")
            if bd.get("penalty_reasons"):
                lines.append(f"  Penalties: {'; '.join(bd['penalty_reasons'])}")
            lines.append("")

        # Recommendation
        lines.append(self.divider())
        lines.append("  RECOMMENDATION")
        lines.append(self.divider())
        best = ranked[0]
        lines.append(f"  1st pick: {best.id} in {best.district} -- score {best.score}/100")
        lines.append(f"            NT${best.effective_monthly_cost:,}/mo for {best.size_ping}p")
        if len(ranked) > 1:
            ru = ranked[1]
            lines.append(f"  Runner-up: {ru.id} in {ru.district} -- score {ru.score}/100")
        lines.append("")

        # Warnings
        budget = prefs.get("max_budget", 20000)
        over = [l for l in ranked if l.effective_monthly_cost > budget]
        if over:
            ids = ", ".join(l.id for l in over)
            lines.append(f"  WARNING: Over budget (NT${budget:,}): {ids}")

        cooking_only = [l for l in ranked if l.allows_cooking]
        if cooking_only:
            ids = ", ".join(l.id for l in cooking_only)
            lines.append(f"  NOTE: Cooking allowed only in: {ids}")

        direct = [l for l in ranked if l.is_direct_owner]
        if direct:
            ids = ", ".join(l.id for l in direct)
            lines.append(f"  NOTE: Direct from owner (save agent fee): {ids}")

        lines.append("")
        return "\n".join(lines)


# ============================================================
# File I/O
# ============================================================

BASE_DIR = Path(__file__).parent
LISTINGS_PATH = BASE_DIR / "listings.json"
PREFS_PATH = BASE_DIR / "preferences.json"


def load_listings() -> list:
    if not LISTINGS_PATH.exists():
        return []
    with open(LISTINGS_PATH) as f:
        data = json.load(f)
    listings = []
    for d in data:
        # Remove computed fields before constructing
        d.pop("effective_monthly_cost", None)
        d.pop("score", None)
        d.pop("score_breakdown", None)
        listings.append(Listing(**d))
    return listings


def save_listings(listings: list):
    data = []
    for l in listings:
        d = asdict(l)
        # Strip computed fields from storage
        d.pop("effective_monthly_cost", None)
        d.pop("score", None)
        d.pop("score_breakdown", None)
        data.append(d)
    with open(LISTINGS_PATH, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def load_preferences() -> dict:
    if not PREFS_PATH.exists():
        return dict(DEFAULT_PREFERENCES)
    with open(PREFS_PATH) as f:
        saved = json.load(f)
    merged = {**DEFAULT_PREFERENCES, **saved}
    merged["weights"] = {**DEFAULT_PREFERENCES["weights"], **saved.get("weights", {})}
    return merged


def compute_effective_cost(l: Listing):
    mgmt = l.extra_fees.get("management", 0) if l.extra_fees else 0
    l.effective_monthly_cost = l.price + mgmt


# ============================================================
# CLI Commands
# ============================================================

def cmd_analyze(args):
    listings = load_listings()
    if not listings:
        print("No listings in listings.json. Use 'add' to populate data first.")
        sys.exit(1)

    prefs = load_preferences()

    # CLI overrides
    if args.budget:
        prefs["max_budget"] = args.budget
    if args.must_cook:
        prefs["must_allow_cooking"] = True
    if args.prefer_cooking:
        prefs["prefer_cooking"] = True
    if args.prefer_district:
        prefs["preferred_districts"] = args.prefer_district
    if args.gender:
        prefs["gender"] = args.gender

    for l in listings:
        compute_effective_cost(l)

    scorer = Scorer(prefs)
    for l in listings:
        scorer.score(l)

    if args.json:
        ranked = sorted(listings, key=lambda x: x.score, reverse=True)
        print(json.dumps([asdict(l) for l in ranked], indent=2, ensure_ascii=False))
    else:
        reporter = Reporter()
        print(reporter.generate(listings, prefs))


def cmd_add(args):
    data = json.loads(args.data)
    listings = load_listings()

    existing_idx = next(
        (i for i, l in enumerate(listings) if l.id == data.get("id")), None
    )

    new = Listing(
        id=data.get("id", ""),
        url=data.get("url", ""),
        price=data.get("price", 0),
        size_ping=data.get("size_ping", 0),
        district=data.get("district", ""),
        address=data.get("address", ""),
        floor=data.get("floor", ""),
        building_type=data.get("building_type", ""),
        amenities=data.get("amenities", []),
        deposit_months=data.get("deposit_months", 2),
        min_lease_months=data.get("min_lease_months", 12),
        allows_cooking=data.get("allows_cooking", False),
        allows_pets=data.get("allows_pets", False),
        gender_restriction=data.get("gender_restriction", "any"),
        nearest_mrt=data.get("nearest_mrt", ""),
        mrt_distance_m=data.get("mrt_distance_m", 0),
        included_in_rent=data.get("included_in_rent", []),
        extra_fees=data.get("extra_fees", {}),
        is_direct_owner=data.get("is_direct_owner", False),
        notes=data.get("notes", []),
    )

    if existing_idx is not None:
        listings[existing_idx] = new
        print(f"Updated: {new.id}")
    else:
        listings.append(new)
        print(f"Added: {new.id}")

    save_listings(listings)


def cmd_show(args):
    listings = load_listings()
    target = next((l for l in listings if l.id == args.listing_id), None)
    if not target:
        print(f"Listing {args.listing_id} not found.")
        sys.exit(1)
    compute_effective_cost(target)
    print(json.dumps(asdict(target), indent=2, ensure_ascii=False))


def cmd_prefs(args):
    prefs = load_preferences()
    print(json.dumps(prefs, indent=2))
    print(f"\nStored at: {PREFS_PATH}")


def cmd_list(args):
    listings = load_listings()
    if not listings:
        print("No listings stored.")
        return
    for l in listings:
        compute_effective_cost(l)
        print(f"  {l.id}  {l.district:<12} NT${l.price:>6,}  {l.size_ping}p  {l.url}")


# ============================================================
# Entry Point
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="591.com.tw rental comparison tool for non-Mandarin speakers"
    )
    sub = parser.add_subparsers(dest="command")

    # analyze
    p_analyze = sub.add_parser("analyze", help="Score and rank all listings")
    p_analyze.add_argument("--budget", type=int, help="Max budget NT$/month")
    p_analyze.add_argument("--must-cook", action="store_true")
    p_analyze.add_argument("--prefer-cooking", action="store_true")
    p_analyze.add_argument("--prefer-district", action="append",
                           help="Preferred district (repeat for multiple)")
    p_analyze.add_argument("--gender", choices=["any", "male_only", "female_only"])
    p_analyze.add_argument("--json", action="store_true", help="Output JSON")

    # add
    p_add = sub.add_parser("add", help="Add/update a listing (JSON string)")
    p_add.add_argument("--data", required=True, help="JSON object with listing fields")

    # show
    p_show = sub.add_parser("show", help="Show one listing's stored data")
    p_show.add_argument("listing_id", help="Listing ID")

    # list
    sub.add_parser("list", help="List all stored listings")

    # prefs
    sub.add_parser("prefs", help="Show current scoring preferences")

    args = parser.parse_args()

    if args.command == "analyze":
        cmd_analyze(args)
    elif args.command == "add":
        cmd_add(args)
    elif args.command == "show":
        cmd_show(args)
    elif args.command == "list":
        cmd_list(args)
    elif args.command == "prefs":
        cmd_prefs(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
