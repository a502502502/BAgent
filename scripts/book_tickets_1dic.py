#!/usr/bin/env python3
"""
scripts/book_tickets_1dic.py — Prenotazione 1-Click su Netwin (via NetwinAutomator UI)
per le 2 schedine ortogonali certificate di Martedì 1 Dicembre 2026:

  1) CORE SICURA (@2.65 | Stake €2.00):
     - 2026-12-01 20:30 CET | Coppa di Svizzera | Losanna vs Grasshoppers        -> MultiGol 1-4 1° Tempo @1.32 (fallback Over 1.5)
     - 2026-12-01 21:00 CET | Premier League    | Coventry City vs Ipswich Town  -> MultiGol 1-4 1° Tempo @1.31 (fallback Over 1.5)
     - 2026-12-01 21:00 CET | Coppa Italia      | Inter vs Genoa                 -> Over 2.5 @1.53

  2) GEMMA ALTA QUOTA (@11.64 | Stake €1.00 — 100% ortogonale, zero partite in comune):
     - 2026-12-01 18:00 CET | DFB Pokal         | Stoccarda vs SG Dynamo Dresden -> Over 1.5 1° Tempo @1.73 (fallback Over 2.5)
     - 2026-12-01 18:00 CET | DFB Pokal         | Holstein Kiel vs Colonia       -> Over 2.5 + Gol @1.86 (fallback Over 2.5)
     - 2026-12-01 20:45 CET | DFB Pokal         | Borussia M'gladbach vs Darmstadt -> Over 2.5 + Gol @1.80 (fallback Over 2.5)
     - 2026-12-01 21:00 CET | Copa del Rey      | CD Extremadura vs Real Betis   -> Over 1.5 1° Tempo @2.01 (fallback Over 2.5)

Uso:
    python scripts/book_tickets_1dic.py --ticket core --stake 2.00
    python scripts/book_tickets_1dic.py --ticket gemma --stake 1.00
    python scripts/book_tickets_1dic.py --ticket both
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.betting.netwin_automator import NetwinAutomator

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("book_tickets_1dic")

CORE_SPECS: List[Dict[str, Any]] = [
    {
        "kickoff_time": "2026-12-01 20:30 CET",
        "tournament": "Coppa di Svizzera",
        "match": "Losanna vs Grasshoppers",
        "home": "Losanna",
        "away": "Grasshoppers",
        "kind": "MG_1T",
        "pick": "MultiGol 1-4 1° Tempo",
        "target_odd": 1.32,
        "fallbacks": [("Under / Over", "Over 1.5"), ("Under / Over", "Over 2.5")],
    },
    {
        "kickoff_time": "2026-12-01 21:00 CET",
        "tournament": "Premier League",
        "match": "Coventry City vs Ipswich Town",
        "home": "Coventry",
        "away": "Ipswich",
        "kind": "MG_1T",
        "pick": "MultiGol 1-4 1° Tempo",
        "target_odd": 1.31,
        "fallbacks": [("Under / Over", "Over 1.5"), ("Under / Over", "Over 2.5")],
    },
    {
        "kickoff_time": "2026-12-01 21:00 CET",
        "tournament": "Coppa Italia",
        "match": "Inter vs Genoa",
        "home": "Inter",
        "away": "Genoa",
        "kind": "ROW_OU",
        "market": "Under / Over",
        "pick": "Over 2.5",
        "target_odd": 1.53,
        "fallbacks": [("Under / Over", "Over 1.5")],
    },
]

GEMMA_SPECS: List[Dict[str, Any]] = [
    {
        "kickoff_time": "2026-12-01 18:00 CET",
        "tournament": "DFB Pokal",
        "match": "Stoccarda vs SG Dynamo Dresden",
        "home": "Stoccarda",
        "away": "Dynamo Dresden",
        "kind": "O15_1T",
        "pick": "Over 1.5 1° Tempo",
        "target_odd": 1.73,
        "fallbacks": [("Under / Over", "Over 2.5")],
    },
    {
        "kickoff_time": "2026-12-01 18:00 CET",
        "tournament": "DFB Pokal",
        "match": "Holstein Kiel vs Colonia",
        "home": "Holstein Kiel",
        "away": "Colonia",
        "kind": "O25_GG",
        "pick": "Over 2.5 + Gol",
        "target_odd": 1.86,
        "fallbacks": [("Under / Over", "Over 2.5"), ("Gol / NoGol", "Gol")],
    },
    {
        "kickoff_time": "2026-12-01 20:45 CET",
        "tournament": "DFB Pokal",
        "match": "Borussia Mönchengladbach vs SV Darmstadt 98",
        "home": "Darmstadt",
        "away": "Borussia",
        "kind": "O25_GG",
        "pick": "Over 2.5 + Gol",
        "target_odd": 1.80,
        "fallbacks": [("Under / Over", "Over 2.5"), ("Gol / NoGol", "Gol")],
    },
    {
        "kickoff_time": "2026-12-01 21:00 CET",
        "tournament": "Copa del Rey",
        "match": "CD Extremadura vs Real Betis",
        "home": "Extremadura",
        "away": "Betis",
        "kind": "O15_1T",
        "pick": "Over 1.5 1° Tempo",
        "target_odd": 2.01,
        "fallbacks": [("Under / Over", "Over 2.5")],
    },
]


def _click_in_detail_tab(auto: NetwinAutomator, tab_patterns: List[str], js_finder: str, arg: Dict[str, Any]) -> bool:
    page = auto.page
    if page is None:
        return False
    for pat in tab_patterns:
        if auto._click_tab(pat):
            page.wait_for_timeout(900)
            try:
                if page.evaluate(js_finder, arg):
                    page.wait_for_timeout(900)
                    return True
            except Exception:
                continue
    return False


def add_leg(auto: NetwinAutomator, spec: Dict[str, Any]) -> Optional[str]:
    if spec["kind"] == "ROW_OU":
        ok = auto.add_match_selection({
            "match": spec["match"],
            "home": spec["home"],
            "away": spec["away"],
            "market": spec["market"],
            "pick": spec["pick"],
            "netwin_odds": spec.get("target_odd"),
        })
        if ok:
            return spec["pick"]
    else:
        if not auto.search_match(spec["home"]):
            auto.search_match(spec["away"])
        auto._row_team = spec["home"]
        auto._row_opponent = spec["away"]
        opened = auto.click_match_row(spec["home"], opponent=spec["away"])
        if not opened:
            auto.search_match(spec["away"])
            auto._row_team = spec["away"]
            auto._row_opponent = spec["home"]
            opened = auto.click_match_row(spec["away"], opponent=spec["home"])

        if opened:
            if spec["kind"] == "MG_1T":
                js = """({targetOdd}) => {
                    const boxes = Array.from(document.querySelectorAll("div, section, li")).filter(el => el.offsetParent);
                    for (const b of boxes) {
                        const t = (b.innerText || "").toUpperCase();
                        if (!t.includes("MULTIGOL") || !(t.includes("1°") || t.includes("1 T") || t.includes("PRIMO"))) continue;
                        if (t.length > 600) continue;
                        const qs = Array.from(b.querySelectorAll(".contenitoreSingolaQuota")).filter(el => el.offsetParent);
                        for (const q of qs) {
                            const qt = (q.innerText || "").replace(/\\s+/g, " ").toUpperCase();
                            if (qt.includes("1-4") || qt.includes("1/4")) { q.click(); return true; }
                        }
                    }
                    return false;
                }"""
                if _click_in_detail_tab(auto, ["1° TEMPO", "PRIMO TEMPO", "MULTIGOL", "TEMPI"], js, {"targetOdd": spec.get("target_odd")}):
                    return spec["pick"]
            elif spec["kind"] == "O15_1T":
                js = """() => {
                    const boxes = Array.from(document.querySelectorAll("div, section, li")).filter(el => el.offsetParent);
                    for (const b of boxes) {
                        const t = (b.innerText || "").toUpperCase();
                        if (!(t.includes("1,5") || t.includes("1.5"))) continue;
                        if (!(t.includes("U/O") || t.includes("OVER") || t.includes("UNDER"))) continue;
                        if (t.length > 500) continue;
                        const qs = Array.from(b.querySelectorAll(".contenitoreSingolaQuota")).filter(el => el.offsetParent);
                        for (const q of qs) {
                            const qt = (q.innerText || "").toUpperCase();
                            if (qt.includes("OVER") && (qt.includes("1.5") || qt.includes("1,5"))) { q.click(); return true; }
                        }
                        if (qs.length === 2) { qs[1].click(); return true; }
                    }
                    return false;
                }"""
                if _click_in_detail_tab(auto, ["1° TEMPO", "PRIMO TEMPO", "TEMPI"], js, {}):
                    return spec["pick"]
            elif spec["kind"] == "O25_GG":
                js = """() => {
                    const boxes = Array.from(document.querySelectorAll("div, section, li")).filter(el => el.offsetParent);
                    for (const b of boxes) {
                        const t = (b.innerText || "").toUpperCase();
                        if (!(t.includes("2.5") || t.includes("2,5")) || !t.includes("GOL")) continue;
                        if (t.length > 600) continue;
                        const qs = Array.from(b.querySelectorAll(".contenitoreSingolaQuota")).filter(el => el.offsetParent);
                        for (const q of qs) {
                            const qt = (q.innerText || "").toUpperCase();
                            if (qt.includes("OVER") && qt.includes("GOL") && !qt.includes("NO")) { q.click(); return true; }
                        }
                    }
                    return false;
                }"""
                if _click_in_detail_tab(auto, ["COMBO", "GOL", "TUTTE"], js, {}):
                    return spec["pick"]

    for fb_mkt, fb_pick in spec.get("fallbacks", []):
        logger.warning(f"Fallback per {spec['match']}: {fb_pick} ({fb_mkt})")
        ok = auto.add_match_selection({
            "match": spec["match"],
            "home": spec["home"],
            "away": spec["away"],
            "market": fb_mkt,
            "pick": fb_pick,
        })
        if ok:
            return fb_pick
    return None


def run_booking(name: str, specs: List[Dict[str, Any]], stake: float, out_file: Path, headless: bool) -> int:
    print("\n" + "=" * 78)
    print(f"🎟️  BAGENT — PRENOTAZIONE NETWIN {name.upper()} (1 DICEMBRE 2026 | €{stake:.2f})")
    print("=" * 78)

    auto = NetwinAutomator(headless=headless)
    if not auto.open_sportsbook():
        print("❌ Impossibile aprire Netwin.")
        return 1

    auto.clear_betslip()
    booked_legs = []
    for spec in specs:
        picked = add_leg(auto, spec)
        if picked:
            booked_legs.append({
                "kickoff_time": spec["kickoff_time"],
                "tournament": spec["tournament"],
                "match_name": spec["match"],
                "target_market": spec["pick"],
                "booked_market": picked,
            })
            print(f"  ✅ {spec['kickoff_time']} | {spec['match']:38s} | {picked}")
        else:
            print(f"  ❌ Non trovata: {spec['match']} ({spec['pick']})")
        if auto.page is not None:
            auto.page.wait_for_timeout(700)

    if len(booked_legs) < len(specs):
        print(f"⚠️  Aggiunte {len(booked_legs)}/{len(specs)} selezioni. Interrotto.")
        auto.close()
        return 2

    res = auto.generate_booking_code(stake=stake)
    code = res.get("booking_code")
    shot_path = None
    if code and auto.page is not None and not auto.page.is_closed():
        shot = ROOT / "reports" / "receipts" / f"prenotazione_{name}_1dic_{code}.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        auto.page.screenshot(path=str(shot), full_page=True)
        shot_path = str(shot)
    auto.close()

    if not res.get("success") or not code:
        print(f"❌ Prenotazione fallita: {res.get('error')}")
        return 3

    print("=" * 78)
    print(f"🎉 {name.upper()} PRENOTATA SU NETWIN! CODICE: {code} | STAKE: €{stake:.2f}")
    if shot_path:
        print(f"📸 Ricevuta: {shot_path}")
    print("=" * 78)

    out_file.write_text(
        json.dumps(
            {
                "ticket_id": f"TICKET_1DIC_{name.upper()}",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "booking_code": code,
                "stake": stake,
                "screenshot": shot_path,
                "status": "BOOKED",
                "selections": booked_legs,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Prenota le schedine del 1 Dicembre 2026 su Netwin.")
    parser.add_argument("--ticket", choices=["core", "gemma", "both"], default="both")
    parser.add_argument("--stake-core", type=float, default=2.00)
    parser.add_argument("--stake-gemma", type=float, default=1.00)
    parser.add_argument("--headless", action="store_true", default=False)
    args = parser.parse_args()

    rc = 0
    if args.ticket in ("core", "both"):
        rc |= run_booking("core_sicura", CORE_SPECS, args.stake_core, ROOT / "data" / "ticket_oggi_booked.json", args.headless)
    if args.ticket in ("gemma", "both"):
        rc |= run_booking("gemma_alta_quota", GEMMA_SPECS, args.stake_gemma, ROOT / "data" / "ticket_quota_alta_oggi.json", args.headless)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
