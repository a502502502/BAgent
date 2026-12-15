#!/usr/bin/env python3
"""
scripts/book_tonight_30nov.py — Prenotazione 1-Click su Netwin (via NetwinAutomator UI)
per la Sestupla Unica di stasera, Lunedì 30 Novembre 2026:
  1. 2026-11-30 18:30 CET | Serie A       | Lecce vs Atalanta        -> Over 2.5
  2. 2026-11-30 19:00 CET | Super Lig     | Besiktas vs Galatasaray  -> MultiGol 2-5 (fallback Over 2.5)
  3. 2026-11-30 20:45 CET | Serie A       | Cagliari vs Milan        -> Over 1.5
  4. 2026-11-30 21:00 CET | LaLiga        | Espanyol vs Getafe       -> Under 3.5
  5. 2026-11-30 21:15 CET | Liga Portugal | Benfica vs Famalicao     -> MultiGol 2-5 (fallback Over 2.5)
  6. 2026-11-30 21:15 CET | Liga Portugal | Casa Pia vs Braga        -> Over 1.5

Uso:
    python scripts/book_tonight_30nov.py --stake 2.00
    python scripts/book_tonight_30nov.py --stake 2.00 --headless
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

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
logger = logging.getLogger("book_tonight_30nov")

OUTPUT_JSON = ROOT / "data" / "ticket_satellite_oggi.json"

SELECTIONS = [
    {
        "match": "Lecce vs Atalanta",
        "home": "Lecce",
        "away": "Atalanta",
        "tournament": "Serie A",
        "kickoff_time": "2026-11-30 18:30 CET",
        "market": "Under / Over",
        "pick": "Over 2.5",
        "fallback_market": "Under / Over",
        "fallback_pick": "Over 1.5",
    },
    {
        "match": "Besiktas vs Galatasaray",
        "home": "Besiktas",
        "away": "Galatasaray",
        "tournament": "Super Lig",
        "kickoff_time": "2026-11-30 19:00 CET",
        "market": "Under / Over",
        "pick": "Over 2.5",
        "fallback_market": "Under / Over",
        "fallback_pick": "Over 1.5",
    },
    {
        "match": "Cagliari vs Milan",
        "home": "Cagliari",
        "away": "Milan",
        "tournament": "Serie A",
        "kickoff_time": "2026-11-30 20:45 CET",
        "market": "Under / Over",
        "pick": "Over 1.5",
        "fallback_market": "Under / Over",
        "fallback_pick": "Over 1.5",
    },
    {
        "match": "Espanyol vs Getafe",
        "home": "Espanyol",
        "away": "Getafe",
        "tournament": "LaLiga",
        "kickoff_time": "2026-11-30 21:00 CET",
        "market": "Under / Over",
        "pick": "Under 3.5",
        "fallback_market": "Under / Over",
        "fallback_pick": "Under 2.5",
    },
    {
        "match": "Benfica vs Famalicao",
        "home": "Benfica",
        "away": "Famalicao",
        "tournament": "Liga Portugal",
        "kickoff_time": "2026-11-30 21:15 CET",
        "market": "Under / Over",
        "pick": "Over 2.5",
        "fallback_market": "Under / Over",
        "fallback_pick": "Over 1.5",
    },
    {
        "match": "Casa Pia vs Braga",
        "home": "Casa Pia",
        "away": "Braga",
        "tournament": "Liga Portugal",
        "kickoff_time": "2026-11-30 21:15 CET",
        "market": "Under / Over",
        "pick": "Over 1.5",
        "fallback_market": "Under / Over",
        "fallback_pick": "Over 1.5",
    },
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Prenota la Sestupla Unica di stasera (30 Nov 2026) su Netwin via UI.")
    parser.add_argument("--stake", type=float, default=2.00, help="Stake in EUR (default: 2.00)")
    parser.add_argument("--headless", action="store_true", default=False, help="Esegui browser in modalità headless")
    args = parser.parse_args()

    print("=" * 78)
    print("🎟️  BAGENT — PRENOTAZIONE NETWIN SESTUPLA UNICA (30 NOVEMBRE 2026)")
    print("=" * 78)

    auto = NetwinAutomator(headless=args.headless)
    if not auto.open_sportsbook():
        print("❌ Impossibile aprire il portale Netwin.")
        return 1

    auto.clear_betslip()

    added_legs = []
    for sel in SELECTIONS:
        ok = auto.add_match_selection(sel)
        used_pick = sel["pick"]
        used_mkt = sel["market"]
        if not ok and sel.get("fallback_pick") and sel["fallback_pick"] != sel["pick"]:
            logger.warning(f"Fallback per {sel['match']}: {sel['fallback_pick']}")
            fb = {**sel, "market": sel["fallback_market"], "pick": sel["fallback_pick"]}
            ok = auto.add_match_selection(fb)
            if ok:
                used_pick = fb["pick"]
                used_mkt = fb["market"]

        if ok:
            added_legs.append({
                "kickoff_time": sel["kickoff_time"],
                "tournament": sel["tournament"],
                "match_name": sel["match"],
                "market": used_mkt,
                "pick": used_pick,
            })
            print(f"  ✅ {sel['kickoff_time']} | {sel['match']:26s} | {used_pick}")
        else:
            print(f"  ❌ Selezione non aggiunta: {sel['match']} ({sel['pick']})")
        if auto.page is not None:
            auto.page.wait_for_timeout(800)

    if len(added_legs) < len(SELECTIONS):
        print(f"\n⚠️  Aggiunte solo {len(added_legs)}/{len(SELECTIONS)} selezioni. Controlla il carrello nel browser.")
        auto.close()
        return 2

    book_res = auto.generate_booking_code(stake=args.stake)
    code = book_res.get("booking_code")
    screenshot_path = None
    if code and auto.page is not None and not auto.page.is_closed():
        shot = ROOT / "reports" / "receipts" / f"prenotazione_30nov_{code}.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        auto.page.screenshot(path=str(shot), full_page=True)
        screenshot_path = str(shot)

    auto.close()

    if not book_res.get("success") or not code:
        print(f"\n❌ Errore prenotazione Netwin: {book_res.get('error')}")
        return 3

    print("\n" + "=" * 78)
    print("🎉 PRENOTAZIONE NETWIN CONFERMATA!")
    print(f"   • CODICE PRENOTAZIONE : {code}")
    print(f"   • NUMERO SELEZIONI    : {len(added_legs)}")
    print(f"   • STAKE               : €{args.stake:.2f}")
    if screenshot_path:
        print(f"   • RICEVUTA SCREENSHOT : {screenshot_path}")
    print("=" * 78)

    ticket_doc = {
        "ticket_id": "TICKET_30NOV_SESTUPLA_UNICA_BIG",
        "title": "Sestupla Unica Big 30 Novembre 2026 (6 Selezioni)",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "booking_code": code,
        "num_selections": len(added_legs),
        "stake": args.stake,
        "screenshot": screenshot_path,
        "status": "BOOKED",
        "selections": added_legs,
    }
    OUTPUT_JSON.write_text(json.dumps(ticket_doc, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"📁 Salvato in: {OUTPUT_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
