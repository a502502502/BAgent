#!/usr/bin/env python3
"""
scripts/book_gemma2_30nov.py — Prenotazione 1-Click su Netwin per GEMMA #2
"Specialisti Invisibili: Cartellini, Corner & MultiGol Tempi" (Lunedì 30 Novembre 2026)

Selezioni (4 mercati specialistici di telemetria pura, zero 1X2 secco):
  1. 2026-11-30 19:00 CET | Ekstraklasa   | Korona Kielce vs Cracovia  -> MultiGol 0-2 1°T + 1-3 2°T (fallback: Gol / 1X + Under 3.5)
  2. 2026-11-30 19:00 CET | Super Lig     | Besiktas vs Galatasaray    -> Over 9.5 Corner (fallback: Over 8.5 Corner / Over 4.5 Cartellini / Gol)
  3. 2026-11-30 21:00 CET | LaLiga        | Espanyol vs Getafe         -> Over 5.5 Cartellini (fallback: Over 4.5 Cartellini / 1X + Under 3.5)
  4. 2026-11-30 21:15 CET | Liga Portugal | Casa Pia vs Braga          -> MultiGol 0-2 1°T + 1-3 2°T (fallback: X2 + Over 1.5 / Over 2.5)

Uso:
    python scripts/book_gemma2_30nov.py --stake 1.00
    python scripts/book_gemma2_30nov.py --stake 1.00 --headless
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
logger = logging.getLogger("book_gemma2_30nov")

OUTPUT_JSON = ROOT / "data" / "ticket_gemma2_oggi.json"


def _click_specialist_over(
    auto: NetwinAutomator,
    tab_patterns: List[str],
    market_regex: str,
    lines: List[str],
) -> Optional[str]:
    """
    Apre il tab specialistico (es. CARTELLINI / ANGOLI) dentro la scheda del match,
    cerca l'accordion U/O corrispondente e clicca OVER sulla prima linea disponibile tra `lines`.
    """
    page = auto.page
    if page is None:
        return None

    # 1. Apri il tab specialistico nella scheda evento
    tab_opened = False
    for pat in tab_patterns:
        tabs = page.locator(f"button, a, li, div, span").filter(has_text=re.compile(f"^({pat})$", re.I))
        for i in range(min(tabs.count(), 8)):
            t = tabs.nth(i)
            try:
                if t.is_visible(timeout=400):
                    t.scroll_into_view_if_needed(timeout=800)
                    t.click(timeout=1500)
                    page.wait_for_timeout(900)
                    tab_opened = True
                    break
            except Exception:
                continue
        if tab_opened:
            break

    if not tab_opened:
        # Prova match parziale sui tab
        for pat in tab_patterns:
            if auto._click_tab(pat):
                tab_opened = True
                page.wait_for_timeout(900)
                break

    # 2. Scorri gli accordion / blocchi di mercato che corrispondono a market_regex (es. U/O CARTELLINI o U/O ANGOLI)
    for line in lines:
        line_comma = line.replace(".", ",")
        try:
            # Cerca intestazioni/blocchi contenenti il nome del mercato e la soglia
            clicked = page.evaluate(
                """({mktRegex, lineDot, lineComma}) => {
                    const re = new RegExp(mktRegex, "i");
                    const containers = Array.from(document.querySelectorAll("div, section, li"));
                    for (const box of containers) {
                        if (!box.offsetParent) continue;
                        const txt = (box.innerText || "").replace(/\\s+/g, " ").trim();
                        if (!txt || txt.length > 500) continue;
                        if (!re.test(txt)) continue;
                        if (!(txt.includes(lineDot) || txt.includes(lineComma))) continue;
                        // Cerca pulsanti quota dentro questo blocco
                        const quotes = Array.from(box.querySelectorAll(".contenitoreSingolaQuota, button")).filter(el => el.offsetParent);
                        // Preferisci esito che contiene esplicitamente OVER + linea, altrimenti la seconda quota (Under=0, Over=1)
                        for (const q of quotes) {
                            const qt = (q.innerText || "").toUpperCase();
                            if (qt.includes("OVER") && (qt.includes(lineDot) || qt.includes(lineComma))) {
                                q.click();
                                return "OVER " + lineDot;
                            }
                        }
                        const singole = Array.from(box.querySelectorAll(".contenitoreSingolaQuota")).filter(el => el.offsetParent);
                        if (singole.length === 2) {
                            singole[1].click();
                            return "OVER " + lineDot;
                        }
                    }
                    return null;
                }""",
                {"mktRegex": market_regex, "lineDot": line, "lineComma": line_comma},
            )
            if clicked:
                page.wait_for_timeout(900)
                return clicked
        except Exception as exc:
            logger.debug(f"Ricerca specialistica linea {line} fallita: {exc}")

    return None


def _click_multigol_tempi(auto: NetwinAutomator) -> Optional[str]:
    """Prova a selezionare MultiGol 0-2 1°T + 1-3 2°T (o variante 0-2/1-3) nel pannello MultiGol/Tempi."""
    page = auto.page
    if page is None:
        return None
    for pat in ("MULTIGOL", "TEMPI", "COMBO", "TUTTE"):
        if auto._click_tab(pat):
            page.wait_for_timeout(800)
            try:
                found = page.evaluate(
                    """() => {
                        const quotes = Array.from(document.querySelectorAll(".contenitoreSingolaQuota, button")).filter(el => el.offsetParent);
                        for (const q of quotes) {
                            const t = (q.innerText || "").replace(/\\s+/g, " ").toUpperCase();
                            if ((t.includes("0-2") || t.includes("0/2")) && (t.includes("1-3") || t.includes("1/3"))) {
                                q.click();
                                return "MultiGol 0-2 1°T + 1-3 2°T";
                            }
                        }
                        return null;
                    }"""
                )
                if found:
                    page.wait_for_timeout(900)
                    return found
            except Exception:
                continue
    return None


def select_gemma2_leg(auto: NetwinAutomator, spec: Dict[str, Any]) -> Optional[str]:
    """Cerca il match, entra nella scheda e seleziona il mercato specialistico (con fallback protetto)."""
    if not auto.search_match(spec["home"]):
        if not auto.search_match(spec["away"]):
            return None

    auto._row_team = spec["home"]
    auto._row_opponent = spec["away"]
    if not auto.click_match_row(spec["home"], opponent=spec["away"]):
        # Retry cercando l'avversario
        if not auto.search_match(spec["away"]):
            return None
        auto._row_team = spec["away"]
        auto._row_opponent = spec["home"]
        if not auto.click_match_row(spec["away"], opponent=spec["home"]):
            return None

    kind = spec["kind"]
    if kind == "CARDS":
        picked = _click_specialist_over(
            auto,
            tab_patterns=["CARTELLINI", "SANZIONI", "SPECIALI", "DISCIPLINARI"],
            market_regex=r"(CARTELLIN|AMMONIZION|U/O\s*CART|SANZION)",
            lines=spec["lines"],
        )
        if picked:
            return f"{picked} Cartellini"
    elif kind == "CORNERS":
        picked = _click_specialist_over(
            auto,
            tab_patterns=["ANGOLI", "CORNER", "CALCI D'ANGOLO", "SPECIALI"],
            market_regex=r"(ANGOL|CORNER|U/O\s*ANG)",
            lines=spec["lines"],
        )
        if picked:
            return f"{picked} Corner"
    elif kind == "MG_TEMPI":
        picked = _click_multigol_tempi(auto)
        if picked:
            return picked

    # Fallback specialistico/combo ad alta quota supportato nativamente da NetwinAutomator
    for fb_mkt, fb_pick in spec["fallbacks"]:
        logger.warning(f"Fallback Gemma #2 per {spec['match']}: {fb_pick} ({fb_mkt})")
        fb_sel = {
            "match": spec["match"],
            "home": spec["home"],
            "away": spec["away"],
            "market": fb_mkt,
            "pick": fb_pick,
        }
        if auto.add_match_selection(fb_sel):
            return fb_pick
    return None


GEMMA2_SPECS: List[Dict[str, Any]] = [
    {
        "kickoff_time": "2026-11-30 19:00 CET",
        "tournament": "Ekstraklasa",
        "match": "Korona Kielce vs Cracovia",
        "home": "Korona Kielce",
        "away": "Cracovia",
        "kind": "MG_TEMPI",
        "target_label": "MultiGol 0-2 1°T + 1-3 2°T",
        "lines": [],
        "fallbacks": [
            ("COMBO", "1X + Under 3.5"),
            ("Gol / NoGol", "Gol"),
            ("Under / Over", "Under 3.5"),
        ],
    },
    {
        "kickoff_time": "2026-11-30 19:00 CET",
        "tournament": "Super Lig",
        "match": "Besiktas vs Galatasaray",
        "home": "Besiktas",
        "away": "Galatasaray",
        "kind": "CORNERS",
        "target_label": "Over 9.5 Corner",
        "lines": ["9.5", "8.5", "10.5"],
        "fallbacks": [
            ("Gol / NoGol", "Gol"),
            ("Under / Over", "Over 2.5"),
        ],
    },
    {
        "kickoff_time": "2026-11-30 21:00 CET",
        "tournament": "LaLiga",
        "match": "Espanyol vs Getafe",
        "home": "Espanyol",
        "away": "Getafe",
        "kind": "CARDS",
        "target_label": "Over 5.5 Cartellini",
        "lines": ["5.5", "4.5", "6.5"],
        "fallbacks": [
            ("COMBO", "1X + Under 3.5"),
            ("Under / Over", "Under 2.5"),
        ],
    },
    {
        "kickoff_time": "2026-11-30 21:15 CET",
        "tournament": "Liga Portugal",
        "match": "Casa Pia vs Braga",
        "home": "Casa Pia",
        "away": "Braga",
        "kind": "MG_TEMPI",
        "target_label": "MultiGol 0-2 1°T + 1-3 2°T",
        "lines": [],
        "fallbacks": [
            ("COMBO", "X2 + Over 1.5"),
            ("Gol / NoGol", "Gol"),
            ("Under / Over", "Over 2.5"),
        ],
    },
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Prenota GEMMA #2 (Specialisti Invisibili) su Netwin.")
    parser.add_argument("--stake", type=float, default=1.00, help="Micro-stake Satellite in EUR (default: 1.00)")
    parser.add_argument("--headless", action="store_true", default=False, help="Esegui browser in modalità headless")
    args = parser.parse_args()

    print("=" * 78)
    print("💎 BAGENT — PRENOTAZIONE NETWIN GEMMA #2 (SPECIALISTI INVISIBILI — 30 NOV)")
    print("=" * 78)

    auto = NetwinAutomator(headless=args.headless)
    if not auto.open_sportsbook():
        print("❌ Impossibile aprire il portale Netwin.")
        return 1

    auto.clear_betslip()

    added_legs = []
    for spec in GEMMA2_SPECS:
        picked = select_gemma2_leg(auto, spec)
        if picked:
            added_legs.append({
                "kickoff_time": spec["kickoff_time"],
                "tournament": spec["tournament"],
                "match_name": spec["match"],
                "target_market": spec["target_label"],
                "booked_market": picked,
            })
            print(f"  ✅ {spec['kickoff_time']} | {spec['match']:26s} | {picked}")
        else:
            print(f"  ❌ Selezione non aggiunta: {spec['match']} ({spec['target_label']})")
        if auto.page is not None:
            auto.page.wait_for_timeout(800)

    if len(added_legs) < len(GEMMA2_SPECS):
        print(f"\n⚠️  Aggiunte {len(added_legs)}/{len(GEMMA2_SPECS)} selezioni. Controlla il carrello.")
        auto.close()
        return 2

    book_res = auto.generate_booking_code(stake=args.stake)
    code = book_res.get("booking_code")
    screenshot_path = None
    if code and auto.page is not None and not auto.page.is_closed():
        shot = ROOT / "reports" / "receipts" / f"prenotazione_gemma2_30nov_{code}.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        auto.page.screenshot(path=str(shot), full_page=True)
        screenshot_path = str(shot)

    auto.close()

    if not book_res.get("success") or not code:
        print(f"\n❌ Errore prenotazione GEMMA #2: {book_res.get('error')}")
        return 3

    print("\n" + "=" * 78)
    print("💎 PRENOTAZIONE NETWIN GEMMA #2 CONFERMATA!")
    print(f"   • CODICE PRENOTAZIONE : {code}")
    print(f"   • NUMERO SELEZIONI    : {len(added_legs)}")
    print(f"   • STAKE               : €{args.stake:.2f}")
    if screenshot_path:
        print(f"   • RICEVUTA SCREENSHOT : {screenshot_path}")
    print("=" * 78)

    ticket_doc = {
        "ticket_id": "TICKET_30NOV_GEMMA2_SPECIALISTI",
        "title": "GEMMA #2 — Specialisti Invisibili (Cartellini, Corner & MultiGol Tempi)",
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
