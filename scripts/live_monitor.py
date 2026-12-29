#!/usr/bin/env python3
"""
scripts/live_monitor.py — BAgent Live Radar Bot (Flashscore + Delta 15' + Telegram).

Monitora in tempo reale tutte le partite live tramite FlashscoreLiveEngine
(minuto, punteggio e telemetria df_st_1_: xG, tiri, SOT, corner, cartellini, falli),
traccia il delta degli ultimi 15 minuti su tiri e corner e invia alert Telegram
solo sui trigger ad alto valore statistico con filtri anti-rumore e stake max 3%.

Esempi d'uso:
    python3 scripts/live_monitor.py                       # loop continuo (Perimetro BAgent, polling 45s)
    python3 scripts/live_monitor.py --once                # scansione singola e uscita
    python3 scripts/live_monitor.py --all-leagues         # include anche EFL / altre leghe
    python3 scripts/live_monitor.py --bankroll 500        # calcola stake live in euro (max 3%)
    python3 scripts/live_monitor.py --simulate --no-telegram  # test offline di tutti i trigger e filtri
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

import requests

from services.football.external.sources.flashscore_live import FlashscoreLiveEngine
from services.live.live_momentum_sniper import (
    AlertCooldownRegistry,
    LiveMatchSnapshot,
    LiveMomentumSniper,
    LiveRadarAlert,
    RollingDeltaTracker,
)

# ─── Configurazione ──────────────────────────────────────────────────────────

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "") or os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
NETWIN_ODDS_PATH = ROOT / "data" / "netwin_live_odds.json"
ACTIVE_TICKETS_PATH = ROOT / "data" / "active_user_tickets.json"

# Keyword Perimetro BAgent (prime divisioni TV/VAR + coppe continentali)
PERIMETER_LEAGUE_KEYWORDS: Tuple[str, ...] = (
    "serie a",
    "premier league",
    "laliga",
    "la liga",
    "primera division",
    "bundesliga",
    "ligue 1",
    "liga portugal",
    "primeira liga",
    "eredivisie",
    "premiership",
    "jupiler",
    "pro league",
    "superliga",
    "eliteserien",
    "allsvenskan",
    "super league",
    "super lig",
    "süper lig",
    "ekstraklasa",
    "hnl",
    "chance liga",
    "liga 1",
    "nb i",
    "mls",
    "liga mx",
    "j1 league",
    "brasileirao",
    "serie a betano",
    "liga profesional",
    "torneo betano",
    "primera a",
    "champions league",
    "europa league",
    "conference league",
    "libertadores",
    "sudamericana",
    "nations league",
    "coppa italia",
    "fa cup",
    "efl cup",
    "copa del rey",
    "dfb pokal",
    "coupe de france",
)

PERIMETER_EXCLUDED_KEYWORDS: Tuple[str, ...] = (
    "women",
    "femmin",
    "femen",
    "u17",
    "u18",
    "u19",
    "u20",
    "u21",
    "u23",
    "youth",
    "primavera",
    "riserve",
    "reserves",
    "serie b",
    "serie c",
    "serie d",
    "2. bundesliga",
    "ligue 2",
    "segunda",
    "championship",
    "league one",
    "league two",
    "national league",
    "friendly",
    "amichev",
    "saudi",
    "qatar",
    "uae",
    "egypt",
    "egitto",
    "iran",
    "iraq",
    "oman",
    "jordan",
    "giordania",
    "algeria",
    "tunisia",
)


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def is_perimeter_league(league: str) -> bool:
    """Ritorna True se il campionato rientra nel Perimetro Tier-1 BAgent."""
    low = _norm(league)
    if not low:
        return False
    if any(bad in low for bad in PERIMETER_EXCLUDED_KEYWORDS):
        return False
    return any(kw in low for kw in PERIMETER_LEAGUE_KEYWORDS)


# ─── Caricamento contesto pre-match (favorita da Netwin + ticket attivi) ────

def load_prematch_favorites(path: Path = NETWIN_ODDS_PATH) -> Dict[str, Tuple[str, float]]:
    """
    Estrae favorita pre-match ('HOME'/'AWAY', quota) da data/netwin_live_odds.json
    per attivare il trigger Assedio senza dipendere da quote hardcodate.
    """
    favs: Dict[str, Tuple[str, float]] = {}
    if not path.exists():
        return favs
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        for m in raw.get("matches", []):
            name = _norm(m.get("match_name", ""))
            mkts = m.get("markets", {}).get("1X2", {})
            q1 = float(mkts.get("1") or 0)
            q2 = float(mkts.get("2") or 0)
            if name and q1 > 1.01 and q2 > 1.01:
                if q1 < q2 and q1 <= 1.60:
                    favs[name] = ("HOME", q1)
                elif q2 < q1 and q2 <= 1.60:
                    favs[name] = ("AWAY", q2)
    except Exception:
        pass
    return favs


def load_active_ticket_labels(path: Path = ACTIVE_TICKETS_PATH) -> Dict[str, str]:
    """Mappa nomi normalizzati di partite presenti nei ticket attivi dell'utente."""
    labels: Dict[str, str] = {}
    if not path.exists():
        return labels
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        tickets = raw if isinstance(raw, list) else raw.get("tickets", [])
        for t in tickets:
            if not isinstance(t, dict):
                continue
            status = str(t.get("status", "")).lower()
            if status in ("won", "lost", "void", "settled", "chiuso"):
                continue
            tid = str(t.get("id") or t.get("ticket_id") or t.get("name") or "Ticket")
            for sel in t.get("selections") or t.get("legs") or []:
                m_name = _norm(str(sel.get("match") or sel.get("match_name") or ""))
                mkt = str(sel.get("market") or sel.get("selection") or "")
                if m_name:
                    labels[m_name] = f"{tid}: {mkt}"
    except Exception:
        pass
    return labels


def _match_lookup(home: str, away: str, mapping: Dict[str, Any]) -> Any:
    key = _norm(f"{home} vs {away}")
    if key in mapping:
        return mapping[key]
    h_toks = [t for t in _norm(home).split() if len(t) >= 4]
    a_toks = [t for t in _norm(away).split() if len(t) >= 4]
    if not h_toks or not a_toks:
        return None
    for k, val in mapping.items():
        if any(t in k for t in h_toks) and any(t in k for t in a_toks):
            return val
    return None


# ─── Telegram ────────────────────────────────────────────────────────────────

def send_telegram_html(message: str, enabled: bool = True) -> bool:
    if not enabled or not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=10,
        )
        if not r.ok:
            print(f"[Telegram] Errore HTTP {r.status_code}: {r.text[:100]}")
            return False
        return True
    except Exception as exc:
        print(f"[Telegram] Errore invio: {exc}")
        return False


# ─── Ciclo di Scansione ──────────────────────────────────────────────────────

def scan_snapshots(
    snapshots: List[LiveMatchSnapshot],
    delta_tracker: RollingDeltaTracker,
    sniper: LiveMomentumSniper,
    cooldown: AlertCooldownRegistry,
    prematch_favs: Dict[str, Tuple[str, float]],
    ticket_labels: Dict[str, str],
    all_leagues: bool = False,
    team_filter: str = "",
) -> List[LiveRadarAlert]:
    """Processa una lista di snapshot live e restituisce i soli alert nuovi filtrati."""
    active_ids: Set[str] = set()
    fresh_alerts: List[LiveRadarAlert] = []
    team_kw = _norm(team_filter)

    for snap in snapshots:
        fid = snap.fixture_id or snap.match_name
        active_ids.add(fid)

        if not all_leagues and snap.league and not is_perimeter_league(snap.league):
            continue
        if team_kw and team_kw not in _norm(snap.match_name):
            continue

        # Applica favorita pre-match se presente nel file quote Netwin
        if snap.pre_match_favorite == "EQUAL":
            fav_match = _match_lookup(snap.home_team, snap.away_team, prematch_favs)
            if fav_match is not None:
                snap.pre_match_favorite, snap.pre_match_odd_favorite = fav_match

        # Aggiorna il delta rolling degli ultimi 15 minuti
        delta_tracker.record_and_enrich(snap)

        ticket_ctx = _match_lookup(snap.home_team, snap.away_team, ticket_labels) or ""
        raw_alerts = sniper.detect_tactical_alerts(snap, ticket_info=ticket_ctx)
        fresh_alerts.extend(cooldown.filter_new(raw_alerts))

    delta_tracker.prune(active_ids)
    cooldown.prune(active_ids)
    return fresh_alerts


def print_alert_console(alert: LiveRadarAlert, bankroll_eur: Optional[float]) -> None:
    stake_pct = min(0.03, alert.recommended_stake_pct)
    stake_txt = f"{stake_pct * 100:.1f}%"
    if bankroll_eur and bankroll_eur > 0:
        stake_txt += f" ({bankroll_eur * stake_pct:.2f} €)"
    print("=" * 76)
    print(f"{alert.urgency} | {alert.title}")
    print(f"⚽ {alert.match_name} ({alert.league or 'Live'}) | {alert.minute}' | {alert.current_score}")
    print(f"📊 {alert.metrics_summary}")
    print(f"🎯 Mercati: {'  |  '.join(alert.recommended_markets)}")
    print(f"📈 Probabilità residua stimata: {alert.estimated_probability_pct:.1f}% | 💰 Stake: {stake_txt}")
    print(f"🧠 {alert.rationale}")
    if alert.ticket_context:
        print(f"🎟️ Ticket attivo: {alert.ticket_context}")


# ─── Modalità Simulazione Offline (test rapido di tutti i trigger e filtri) ──

def run_simulation(bankroll_eur: Optional[float], send_tg: bool) -> int:
    print("=" * 76)
    print("🧪 BAgent Live Radar — SIMULAZIONE TRIGGER & FILTRI ANTI-RUMORE")
    print("=" * 76)
    tracker = RollingDeltaTracker(window_minutes=15)
    sniper = LiveMomentumSniper()
    cooldown = AlertCooldownRegistry()

    # Step 1: popola storico 15 minuti prima per il match di Pressione Finale
    baseline = LiveMatchSnapshot(
        fixture_id="sim_late",
        match_name="Tottenham vs Brighton",
        league="Inghilterra: Premier League",
        minute=60,
        home_team="Tottenham",
        away_team="Brighton",
        home_goals=1,
        away_goals=1,
        home_shots=7,
        away_shots=6,
        home_shots_on_target=3,
        away_shots_on_target=2,
        home_corners=3,
        away_corners=2,
        xg_home=0.95,
        xg_away=0.80,
    )
    tracker.record_and_enrich(baseline)

    # Step 2: scenari live correnti (include anche 2 scenari che DEVONO essere bloccati dai filtri)
    scenarios = [
        # 1. Assedio Favorita sotto
        LiveMatchSnapshot(
            fixture_id="sim_siege",
            match_name="Everton vs Manchester City",
            league="Inghilterra: Premier League",
            minute=38,
            home_team="Everton",
            away_team="Manchester City",
            home_goals=1,
            away_goals=0,
            home_shots=3,
            away_shots=11,
            home_shots_on_target=1,
            away_shots_on_target=4,
            home_corners=1,
            away_corners=6,
            xg_home=0.35,
            xg_away=1.35,
            pre_match_favorite="AWAY",
            pre_match_odd_favorite=1.52,
        ),
        # 2. Espulsione a partita aperta
        LiveMatchSnapshot(
            fixture_id="sim_red",
            match_name="Benfica vs Sporting CP",
            league="Portogallo: Liga Portugal",
            minute=54,
            home_team="Benfica",
            away_team="Sporting CP",
            home_goals=1,
            away_goals=1,
            home_shots=10,
            away_shots=7,
            home_shots_on_target=4,
            away_shots_on_target=3,
            home_corners=5,
            away_corners=3,
            home_yellow_cards=2,
            away_yellow_cards=3,
            away_red_cards=1,
            home_fouls=11,
            away_fouls=14,
            xg_home=1.40,
            xg_away=0.95,
        ),
        # 3. 0-0 Intervallo ad alto volume
        LiveMatchSnapshot(
            fixture_id="sim_ht00",
            match_name="Ajax vs Feyenoord",
            league="Olanda: Eredivisie",
            minute=45,
            home_team="Ajax",
            away_team="Feyenoord",
            home_goals=0,
            away_goals=0,
            home_shots=9,
            away_shots=7,
            home_shots_on_target=4,
            away_shots_on_target=2,
            home_corners=5,
            away_corners=3,
            xg_home=1.10,
            xg_away=0.72,
        ),
        # 4. Pressione finale 15' (con delta reale rispetto al 60')
        LiveMatchSnapshot(
            fixture_id="sim_late",
            match_name="Tottenham vs Brighton",
            league="Inghilterra: Premier League",
            minute=75,
            home_team="Tottenham",
            away_team="Brighton",
            home_goals=1,
            away_goals=1,
            home_shots=12,
            away_shots=8,
            home_shots_on_target=5,
            away_shots_on_target=3,
            home_corners=6,
            away_corners=3,
            xg_home=1.80,
            xg_away=1.05,
        ),
        # 5. FILTRO ANTI-RUMORE: partita chiusa 3-0 al 72' -> DEVE produrre 0 alert
        LiveMatchSnapshot(
            fixture_id="sim_closed",
            match_name="Bayern Monaco vs Augsburg",
            league="Germania: Bundesliga",
            minute=72,
            home_team="Bayern Monaco",
            away_team="Augsburg",
            home_goals=3,
            away_goals=0,
            home_shots=19,
            away_shots=2,
            home_shots_on_target=8,
            away_shots_on_target=0,
            home_corners=9,
            away_corners=1,
            away_red_cards=1,
            xg_home=2.90,
            xg_away=0.20,
        ),
        # 6. FILTRO ANTI-RUMORE: 5 gialli in Norvegia -> NIENTE alert cartellini
        LiveMatchSnapshot(
            fixture_id="sim_nordic",
            match_name="Rosenborg vs Molde",
            league="Norvegia: Eliteserien",
            minute=64,
            home_team="Rosenborg",
            away_team="Molde",
            home_goals=1,
            away_goals=1,
            home_shots=6,
            away_shots=6,
            home_shots_on_target=2,
            away_shots_on_target=2,
            home_corners=3,
            away_corners=3,
            home_yellow_cards=3,
            away_yellow_cards=2,
            home_fouls=11,
            away_fouls=10,
        ),
    ]

    alerts = scan_snapshots(scenarios, tracker, sniper, cooldown, {}, {}, all_leagues=False)
    print(f"📡 Alert generati: {len(alerts)} (partite chiuse e cartellini nordici filtrati)\n")
    for alert in alerts:
        print_alert_console(alert, bankroll_eur)
        if send_tg:
            send_telegram_html(alert.format_telegram_html(bankroll_eur), enabled=True)
    return 0


# ─── Loop Principale ─────────────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="BAgent Live Radar Bot (Flashscore + Delta 15' + Telegram)")
    parser.add_argument("--once", action="store_true", help="Esegue una sola scansione live ed esce.")
    parser.add_argument("--simulate", action="store_true", help="Simula tutti i trigger e filtri offline.")
    parser.add_argument("--interval", type=int, default=45, help="Secondi tra due cicli di polling (default: 45).")
    parser.add_argument("--all-leagues", action="store_true", help="Include anche campionati fuori Perimetro Tier-1.")
    parser.add_argument("--team", type=str, default="", help="Filtra su una squadra specifica (es. 'Everton').")
    parser.add_argument(
        "--bankroll",
        type=float,
        default=float(os.getenv("BANKROLL_EUR", "200")),
        help="Bankroll in euro per il calcolo dello stake live (max 3%%).",
    )
    parser.add_argument("--no-telegram", action="store_true", help="Disabilita l'invio su Telegram (solo console).")
    args = parser.parse_args(argv)

    send_tg = not args.no_telegram
    if args.simulate:
        return run_simulation(args.bankroll, send_tg=send_tg)

    engine = FlashscoreLiveEngine()
    delta_tracker = RollingDeltaTracker(window_minutes=15)
    sniper = LiveMomentumSniper()
    cooldown = AlertCooldownRegistry()
    prematch_favs = load_prematch_favorites()
    ticket_labels = load_active_ticket_labels()

    scope_txt = "TUTTI I CAMPIONATI" if args.all_leagues else "PERIMETRO BAGENT (Tier-1 TV/VAR)"
    print("=" * 76)
    print(f"📡 BAgent Live Radar ATTIVO — {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")
    print(f"🌍 Scope: {scope_txt} | ⏱ Polling: {args.interval}s | 💰 Bankroll: {args.bankroll:.0f} € (max 3% live)")
    print(f"📊 Favorite pre-match caricate: {len(prematch_favs)} | 🎟️ Ticket attivi: {len(ticket_labels)}")
    print(f"📲 Telegram: {'ATTIVO' if (send_tg and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID) else 'OFF (solo console)'}")
    print("=" * 76)

    if send_tg and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID and not args.once:
        send_telegram_html(
            f"📡 <b>BAgent Live Radar ATTIVO</b>\n"
            f"🌍 Scope: {scope_txt}\n"
            f"⏱ Polling ogni {args.interval}s | Delta tiri/corner 15'\n"
            f"💰 Stake live max: 3% ({args.bankroll * 0.03:.2f} €)",
            enabled=True,
        )

    cycle = 0
    while True:
        cycle += 1
        now_s = datetime.now().strftime("%H:%M:%S")
        try:
            snapshots = engine.get_enriched_live_snapshots(max_workers=10)
        except Exception as exc:
            print(f"[{now_s}] ⚠ Errore feed Flashscore: {exc}")
            snapshots = []

        if args.all_leagues:
            in_scope = snapshots
        else:
            in_scope = [s for s in snapshots if is_perimeter_league(s.league)]

        alerts = scan_snapshots(
            snapshots=snapshots,
            delta_tracker=delta_tracker,
            sniper=sniper,
            cooldown=cooldown,
            prematch_favs=prematch_favs,
            ticket_labels=ticket_labels,
            all_leagues=args.all_leagues,
            team_filter=args.team,
        )

        print(
            f"[{now_s}] Ciclo #{cycle} — Live Flashscore: {len(snapshots)} | "
            f"In scope: {len(in_scope)} | Nuovi alert: {len(alerts)}"
        )
        for alert in alerts:
            print_alert_console(alert, args.bankroll)
            send_telegram_html(alert.format_telegram_html(args.bankroll), enabled=send_tg)

        if args.once:
            break
        time.sleep(max(15, args.interval))

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nRadar live fermato.")
