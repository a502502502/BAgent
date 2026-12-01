#!/usr/bin/env python3
"""
scripts/genera_schedina_completa_netwin.py — Prenotazione Netwin con Gate Fail-Closed.

Ogni evento viene arricchito con i campi guard (`team_leagues` da `team_league_2026`,
`standings` / `require_verified_standings_framing=True`, `kickoff_time` +
`secondary_kickoff_time`/`date_verified`) e validato tramite `StrictTicketPipeline.for_certification()`
PRIMA di aprire Netwin o aggiungere selezioni al carrello.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

root = Path(__file__).resolve().parent.parent
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

from services.betting.strict_ticket_pipeline import (
    MarketCandidate,
    StrictTicketPipeline,
    TicketValidationReport,
)
from services.football.team_league_resolver import TeamLeagueResolver, load_production_team_league_map

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Specifiche strutturate con campi guard (le squadre fuori perimetro come Paok B / OFK Vrsac
# vengono intercettate e bloccate prima di qualsiasi interazione Playwright con Netwin).
DEFAULT_EVENT_SPECS: List[Dict[str, Any]] = [
    {
        "alias": "8376",
        "team_name": "Backa Topola",
        "match_name": "TSC Backa Topola vs Vojvodina",
        "tournament": "SuperLiga Serbia",
        "market_name": "1X + Over 1.5",
        "market_type": "COMBO",
        "bookmaker_odd": 1.42,
        "xg_home": 1.65,
        "xg_away": 1.10,
        "macro_tab": "Combo 1X2",
        "sub_tab": "DC+U/O",
        "odd_filter": "1X + OV",
        "kickoff_time": "2026-12-01 18:00 CET",
        "secondary_kickoff_time": "2026-12-01 18:00 CET",
        "date_verified": True,
        "standings": None,
        "require_verified_standings_framing": True,
        "sixth_sense_analysis": "Analisi neutra/fattuale basata su telemetria stagionale SuperLiga Serbia 2026.",
    },
    {
        "alias": "8374",
        "team_name": "Paok",
        "match_name": "Paok B vs Iraklis",
        "tournament": "Super League 2 Grecia",
        "market_name": "1X + MultiGol 1-5",
        "market_type": "COMBO",
        "bookmaker_odd": 1.38,
        "xg_home": 1.45,
        "xg_away": 1.05,
        "macro_tab": "Combo 1X2",
        "sub_tab": "DC+MG",
        "odd_filter": "1X + MG",
        "kickoff_time": "2026-12-01 15:00 CET",
        "secondary_kickoff_time": None,
        "date_verified": False,
        "standings": None,
        "require_verified_standings_framing": True,
        "sixth_sense_analysis": "Analisi neutra/fattuale basata su telemetria stagionale.",
    },
    {
        "alias": "8892",
        "team_name": "Vrsac",
        "match_name": "OFK Vrsac vs Zemun",
        "tournament": "Prva Liga Serbia",
        "market_name": "1X + MultiGol 1-5",
        "market_type": "COMBO",
        "bookmaker_odd": 1.40,
        "xg_home": 1.40,
        "xg_away": 1.00,
        "macro_tab": "Combo 1X2",
        "sub_tab": "DC+MG",
        "odd_filter": "1X + MG",
        "kickoff_time": "2026-12-01 14:00 CET",
        "secondary_kickoff_time": None,
        "date_verified": False,
        "standings": None,
        "require_verified_standings_framing": True,
        "sixth_sense_analysis": "Analisi neutra/fattuale basata su telemetria stagionale.",
    },
]


def build_guard_enriched_candidates(
    specs: Optional[List[Dict[str, Any]]] = None,
    resolver: Optional[TeamLeagueResolver] = None,
) -> List[MarketCandidate]:
    """Popola `team_leagues`, `standings`/`require_verified_standings_framing`, e date cross-source."""
    res = resolver or TeamLeagueResolver()
    items = specs if specs is not None else DEFAULT_EVENT_SPECS
    candidates: List[MarketCandidate] = []
    for spec in items:
        match_name = spec.get("match_name") or spec["team_name"]
        team_leagues = spec.get("team_leagues")
        if team_leagues is None:
            team_leagues = res.resolve_match_leagues(match_name)
        candidates.append(
            MarketCandidate(
                match_name=match_name,
                tournament=spec.get("tournament", ""),
                market_name=spec.get("market_name", ""),
                bookmaker_odd=float(spec.get("bookmaker_odd", 1.35)),
                market_type=spec.get("market_type", "COMBO"),
                xg_home=spec.get("xg_home"),
                xg_away=spec.get("xg_away"),
                home_matches_played=int(spec.get("home_matches_played", 10)),
                away_matches_played=int(spec.get("away_matches_played", 10)),
                kickoff_time=spec.get("kickoff_time"),
                secondary_kickoff_time=spec.get("secondary_kickoff_time"),
                date_verified=spec.get("date_verified"),
                team_leagues=tuple(team_leagues) if team_leagues else None,
                standings=spec.get("standings"),
                require_verified_standings_framing=bool(spec.get("require_verified_standings_framing", True)),
                sixth_sense_analysis=spec.get("sixth_sense_analysis", ""),
            )
        )
    return candidates


def validate_before_booking(
    specs: Optional[List[Dict[str, Any]]] = None,
    bankroll: float = 100.0,
    proposed_stake: Optional[float] = None,
) -> TicketValidationReport:
    """Esegue la validazione fail-closed obbligatoria prima di qualsiasi prenotazione su Netwin."""
    candidates = build_guard_enriched_candidates(specs)
    pipeline = StrictTicketPipeline.for_certification(
        team_league_map=load_production_team_league_map(),
        require_verified_date=True,
    )
    return pipeline.validate_ticket(candidates, current_bankroll=bankroll, proposed_stake=proposed_stake)


def book_gemme_ticket(
    specs: Optional[List[Dict[str, Any]]] = None,
    bankroll: float = 100.0,
    proposed_stake: Optional[float] = None,
    output_json: Optional[Path] = None,
) -> int:
    active_specs = specs if specs is not None else DEFAULT_EVENT_SPECS
    report = validate_before_booking(active_specs, bankroll=bankroll, proposed_stake=proposed_stake)
    if not report.passed:
        print("🛑 PRENOTAZIONE NETWIN BLOCCATA DAI GUARD DI INTEGRITÀ (Fail-Closed):")
        for reason in report.rejection_reasons:
            print(f"  ❌ {reason}")
        return 1

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        print("1. Connessione a Netwin...")
        page.goto("https://www.netwin.it/scommesse", wait_until="networkidle", timeout=45000)
        time.sleep(2)

        try:
            cookie_btn = page.locator(
                "button:has-text('Accetta tutti'), #CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll"
            ).first
            if cookie_btn.is_visible(timeout=3000):
                cookie_btn.click()
                time.sleep(1)
        except Exception:
            pass

        def select_event_odds(alias: str, team_name: str, macro_tab: str, sub_tab: str, odd_filter: str):
            print(f"\n--- Inserimento {team_name} (Alias {alias}) ---")
            search_input = page.locator("#match-search-input")
            search_input.click()
            search_input.fill(alias)
            page.keyboard.press("Enter")
            time.sleep(2)

            match_row = page.locator(f":text('{team_name}')").first
            if match_row.is_visible(timeout=3000):
                match_row.click()
                time.sleep(1.5)

            macro = page.locator(f".elemento-macro:has-text('{macro_tab}')").first
            if macro.is_visible(timeout=2000):
                macro.click()
                time.sleep(1)

            if sub_tab:
                sub = page.locator(f":text('{sub_tab}')").first
                if sub.is_visible(timeout=2000):
                    sub.click()
                    time.sleep(1)

            visible_odds = page.locator(".tipoQuotazione_1:visible").all()
            print(f"Quote visibili per {team_name}: {len(visible_odds)}")
            if visible_odds:
                visible_odds[0].scroll_into_view_if_needed()
                visible_odds[0].click(force=True)
                time.sleep(1.5)
                print(f"✅ Quota aggiunta per {team_name}")
            else:
                print(f"⚠️ Nessuna quota trovata direttamente per {team_name}")

        for spec in active_specs:
            select_event_odds(
                spec["alias"],
                spec["team_name"],
                spec.get("macro_tab", "Combo 1X2"),
                spec.get("sub_tab", ""),
                spec.get("odd_filter", ""),
            )

        print("\nConfigurazione Carrello e Prenotazione...")
        mult_btn = page.locator("button:has-text('MULTIPLA'), div:has-text('MULTIPLA')").first
        if mult_btn.is_visible():
            mult_btn.click()
            time.sleep(0.5)

        prenota_btn = page.locator("button:has-text('PRENOTA'), div:has-text('PRENOTA'), a:has-text('PRENOTA')").last
        if prenota_btn.is_visible(timeout=3000):
            prenota_btn.click()
            time.sleep(3)
            print("Pulsante PRENOTA cliccato!")

        screenshot_path = root / "reports" / "prenotazione_netwin_ufficiale.png"
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshot_path))
        print(f"Screenshot salvato in: {screenshot_path}")

        prenotazione_block = page.locator(":text-matches('\\b\\d{5,7}\\b')").all()
        extracted_codes = []
        for pb in prenotazione_block:
            try:
                txt = pb.inner_text().strip()
                if txt.isdigit() and len(txt) in [5, 6, 7]:
                    extracted_codes.append(txt)
            except Exception:
                pass

        codes_list = sorted(set(extracted_codes))
        print("Codici di prenotazione individuati:", codes_list)
        browser.close()

    if output_json is not None:
        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": report.certification_label,
            "total_odds": report.total_odds,
            "recommended_stake": report.recommended_stake,
            "potential_win": report.potential_win,
            "booking_codes": codes_list,
            "legs": [
                {
                    "match": rep.candidate.match_name,
                    "tournament": rep.candidate.tournament,
                    "kickoff_time": rep.candidate.kickoff_time,
                    "secondary_kickoff_time": rep.candidate.secondary_kickoff_time,
                    "date_verified": rep.candidate.date_verified,
                    "team_leagues": list(rep.candidate.team_leagues) if rep.candidate.team_leagues else None,
                    "standings": rep.candidate.standings if isinstance(rep.candidate.standings, dict) else None,
                    "require_verified_standings_framing": rep.candidate.require_verified_standings_framing,
                    "market": rep.candidate.market_name,
                    "odd": rep.candidate.bookmaker_odd,
                    "verdict": rep.verdict,
                    "certification_label": rep.certification_label,
                }
                for rep in report.legs_reports
                if rep.passed and rep.verdict in {"STELLA", "OCCHIO"}
            ],
        }
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(book_gemme_ticket())
