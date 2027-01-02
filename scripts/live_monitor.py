#!/usr/bin/env python3
"""
scripts/live_monitor.py — BAgent Live Radar v2
(Flashscore + Delta 15' + Netwin Live 1.35-2.10 + Diario Hit Rate + Hedge/Partita Morta + Telegram + Dashboard Web).

Esempi d'uso:
    python3 scripts/live_monitor.py --dashboard --bankroll 300
    python3 scripts/live_monitor.py --once --no-telegram
    python3 scripts/live_monitor.py --all-leagues --strict-odds --bankroll 300
    python3 scripts/live_monitor.py --simulate --no-telegram --bankroll 300
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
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

from services.football.external.sources.flashscore_live import (
    FlashscoreLiveEngine,
    _feed_int,
    _feed_minute,
)
from services.live.live_momentum_sniper import (
    AlertCooldownRegistry,
    LiveMatchSnapshot,
    LiveMomentumSniper,
    LiveRadarAlert,
    RollingDeltaTracker,
)
from services.live.netwin_live_odds import (
    DEFAULT_MAX_LIVE_ODD,
    DEFAULT_MIN_LIVE_ODD,
    LiveDoublePairer,
    NetwinLiveMatchOdds,
    NetwinLiveOddsProvider,
    _match_quote_and_key,
    filter_alerts_by_live_odds_band,
    find_match_live_odds,
    reserve_live_selection,
)
from services.live.radar_dashboard import start_dashboard_server
from services.live.radar_journal import RadarJournal
from services.live.telegram_radar_bot import (
    RadarRuntimeState,
    TelegramRadarCommander,
    compute_warmup_signals,
)
from services.live.ticket_guard import TicketLiveGuard, load_active_tickets

# ─── Configurazione ──────────────────────────────────────────────────────────

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "") or os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
NETWIN_ODDS_PATH = ROOT / "data" / "netwin_live_odds.json"
ACTIVE_TICKETS_PATH = ROOT / "data" / "active_user_tickets.json"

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

PERIMETER_ALLOWED_COUNTRIES: Tuple[str, ...] = (
    "england", "inghilterra",
    "italy", "italia",
    "spain", "spagna",
    "germany", "germania",
    "france", "francia",
    "portugal", "portogallo",
    "netherlands", "olanda", "paesi bassi",
    "scotland", "scozia",
    "belgium", "belgio",
    "denmark", "danimarca",
    "norway", "norvegia",
    "sweden", "svezia",
    "greece", "grecia",
    "turkey", "turchia", "turkiye",
    "switzerland", "svizzera",
    "austria",
    "poland", "polonia",
    "croatia", "croazia",
    "serbia",
    "czech republic", "czechia", "repubblica ceca", "cechia",
    "romania",
    "hungary", "ungheria",
    "ukraine", "ucraina",
    "usa", "stati uniti",
    "mexico", "messico",
    "japan", "giappone",
    "brazil", "brasile",
    "argentina",
    "colombia",
    "uruguay",
    "chile", "cile",
    "peru",
    "ecuador",
    "paraguay",
    "europe", "europa",
    "south america", "sudamerica",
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
    "serieb",
    "serie c",
    "serie d",
    "2 bundesliga",
    "bundesliga2",
    "2 liga",
    "ligue 2",
    "ligue2",
    "laliga2",
    "laliga 2",
    "la liga 2",
    "liga portugal 2",
    "liga2",
    "liga 2",
    "super league 2",
    "eerste divisie",
    "challenger pro league",
    "1 lig",
    "1 division",
    "division 2",
    "nb ii",
    "primera nacional",
    "primera rfef",
    "segunda",
    "championship",
    "league one",
    "league two",
    "national league",
    "fa trophy",
    "efl trophy",
    "nifl",
    "lowland",
    "tercera",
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
    "uganda",
    "jamaica",
    "mauritania",
    "kenya",
    "ghana",
    "nigeria",
    "tanzania",
    "ethiopia",
    "rwanda",
    "cameroon",
    "gambia",
    "northern ireland",
    "irlanda del nord",
)


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def is_perimeter_league(league: str) -> bool:
    """Ritorna True solo per prime divisioni principali (Perimetro Tier-1 BAgent), bloccando ogni seconda categoria."""
    raw = (league or "").strip()
    low = _norm(raw)
    if not low:
        return False
    if any(bad in low for bad in PERIMETER_EXCLUDED_KEYWORDS):
        return False
    if ":" in raw:
        country_raw, comp_raw = raw.split(":", 1)
        country = _norm(country_raw)
        comp = _norm(comp_raw)
        if country and country not in PERIMETER_ALLOWED_COUNTRIES:
            return False
        if (re.search(r"\b(?:2|3|4|ii|iii|b|c|d)\b", comp) or re.search(r"[a-z][23]\b", comp)) and "j1" not in comp and "nb i" not in comp:
            return False
    return any(kw in low for kw in PERIMETER_LEAGUE_KEYWORDS)


def load_prematch_favorites(path: Path = NETWIN_ODDS_PATH) -> Dict[str, Tuple[str, float]]:
    """Estrae favorita pre-match ('HOME'/'AWAY', quota <= 1.60) da data/netwin_live_odds.json."""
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
    for t in load_active_tickets(path):
        tid = str(t.get("id") or t.get("ticket_id") or t.get("name") or "Ticket")
        for sel in t.get("selections") or t.get("legs") or []:
            m_name = _norm(str(sel.get("match") or sel.get("match_name") or ""))
            mkt = str(sel.get("market") or sel.get("selection") or "")
            if m_name:
                labels[m_name] = f"{tid}: {mkt}"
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


def _snapshots_from_feed_rows(
    engine: FlashscoreLiveEngine,
    rows: List[Dict[str, Any]],
    all_leagues: bool,
    team_filter: str = "",
    max_workers: int = 10,
) -> Tuple[List[LiveMatchSnapshot], int]:
    """Costruisce snapshot live e scarica df_st_1_ solo per le partite in scope (più veloce)."""
    team_kw = _norm(team_filter)
    total_live = 0
    in_scope: List[LiveMatchSnapshot] = []

    for row in rows:
        if row.get("status_code") not in engine.LIVE_STATUS:
            continue
        hg = _feed_int(row.get("home_score"))
        ag = _feed_int(row.get("away_score"))
        if hg is None or ag is None:
            continue
        total_live += 1
        league = str(row.get("league") or "")
        match_name = f"{row['home']} vs {row['away']}"
        if not all_leagues and league and not is_perimeter_league(league):
            continue
        if team_kw and team_kw not in _norm(match_name):
            continue

        in_scope.append(
            LiveMatchSnapshot(
                fixture_id=str(row.get("match_id") or ""),
                match_name=match_name,
                minute=_feed_minute(str(row.get("period") or ""), str(row.get("status_code") or "")),
                home_team=row["home"],
                away_team=row["away"],
                home_goals=hg,
                away_goals=ag,
                home_yellow_cards=_feed_int(row.get("home_yellow")) or 0,
                away_yellow_cards=_feed_int(row.get("away_yellow")) or 0,
                home_red_cards=_feed_int(row.get("home_red")) or 0,
                away_red_cards=_feed_int(row.get("away_red")) or 0,
                ht_home_goals=_feed_int(row.get("ht_home")),
                ht_away_goals=_feed_int(row.get("ht_away")),
                league=league,
            )
        )

    def _enrich(snap: LiveMatchSnapshot) -> LiveMatchSnapshot:
        st = engine.fetch_match_stats(snap.fixture_id)
        if st:
            snap.xg_home = st.get("home_xg")
            snap.xg_away = st.get("away_xg")
            snap.home_shots = int(st.get("home_shots") or 0)
            snap.away_shots = int(st.get("away_shots") or 0)
            snap.home_shots_on_target = int(st.get("home_sot") or 0)
            snap.away_shots_on_target = int(st.get("away_sot") or 0)
            snap.home_corners = int(st.get("home_corners") or 0)
            snap.away_corners = int(st.get("away_corners") or 0)
            if st.get("home_yellow") is not None:
                snap.home_yellow_cards = int(st.get("home_yellow") or 0)
            if st.get("away_yellow") is not None:
                snap.away_yellow_cards = int(st.get("away_yellow") or 0)
            if st.get("home_red") is not None:
                snap.home_red_cards = max(snap.home_red_cards, int(st.get("home_red") or 0))
            if st.get("away_red") is not None:
                snap.away_red_cards = max(snap.away_red_cards, int(st.get("away_red") or 0))
            if st.get("home_fouls") is not None:
                snap.home_fouls = int(st.get("home_fouls") or 0)
            if st.get("away_fouls") is not None:
                snap.away_fouls = int(st.get("away_fouls") or 0)
        inc = engine.fetch_match_incidents(snap.fixture_id)
        if inc:
            snap.incidents = inc
        return snap

    if in_scope:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            list(pool.map(_enrich, in_scope))
    return in_scope, total_live


def _extract_upcoming_queue(
    feed_rows_today: List[Dict[str, Any]],
    feed_rows_tomorrow: Optional[List[Dict[str, Any]]] = None,
    team_filter: str = "",
    now_ts: Optional[int] = None,
    limit: int = 160,
    feed_rows_day2: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """Estrae le partite programmate (status_code == '1') di oggi, domani e dopodomani ordinate per kickoff.

    Ogni voce porta sempre data e ora italiana esplicite (Regola #76) e il flag `in_perimeter`.
    Tutte le partite dei campionati principali (Perimetro Tier-1) vengono sempre mantenute senza tagli.
    """
    from datetime import timedelta, timezone
    try:
        from zoneinfo import ZoneInfo
        tz_it = ZoneInfo("Europe/Rome")
    except Exception:
        tz_it = timezone(timedelta(hours=1))

    eff_now = int(now_ts if now_ts is not None else time.time())
    dt_now = datetime.fromtimestamp(eff_now, tz=tz_it)
    today_date = dt_now.date()
    tomorrow_date = today_date + timedelta(days=1)
    day2_date = today_date + timedelta(days=2)
    weekdays_it = ("LUN", "MAR", "MER", "GIO", "VEN", "SAB", "DOM")

    team_kw = _norm(team_filter)
    seen: Set[str] = set()
    tier1_queue: List[Dict[str, Any]] = []
    extra_queue: List[Dict[str, Any]] = []
    total_upcoming = 0

    all_rows = list(feed_rows_today or []) + list(feed_rows_tomorrow or []) + list(feed_rows_day2 or [])
    for row in all_rows:
        if str(row.get("status_code") or "") != "1":
            continue
        mid = str(row.get("match_id") or "").strip()
        home = str(row.get("home") or "").strip()
        away = str(row.get("away") or "").strip()
        if not home or not away:
            continue
        dedup_key = mid or _norm(f"{home} vs {away}")
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        kickoff_ts = int(row.get("kickoff_ts") or 0)
        if kickoff_ts <= 0 or kickoff_ts < (eff_now - 300):
            continue

        total_upcoming += 1
        league = str(row.get("league") or "").strip()
        match_name = f"{home} vs {away}"
        if team_kw and team_kw not in _norm(match_name):
            continue

        dt_ko = datetime.fromtimestamp(kickoff_ts, tz=tz_it)
        ko_date = dt_ko.date()
        if ko_date == today_date:
            day_bucket = "OGGI"
            day_label = "OGGI"
        elif ko_date == tomorrow_date:
            day_bucket = "DOMANI"
            day_label = "DOMANI"
        elif ko_date == day2_date:
            day_bucket = "DOPODOMANI"
            day_label = f"{weekdays_it[ko_date.weekday()]} {dt_ko.strftime('%d/%m')}"
        else:
            day_bucket = dt_ko.strftime("%d/%m")
            day_label = f"{weekdays_it[ko_date.weekday()]} {dt_ko.strftime('%d/%m')}"

        tz_abbr = dt_ko.tzname() or "CET"
        in_perim = is_perimeter_league(league)
        entry = {
            "fixture_id": mid,
            "match_name": match_name,
            "home_team": home,
            "away_team": away,
            "league": league,
            "in_perimeter": in_perim,
            "kickoff_ts": kickoff_ts,
            "kickoff_time": dt_ko.strftime(f"%d/%m/%Y %H:%M {tz_abbr}"),
            "kickoff_hhmm": dt_ko.strftime("%H:%M"),
            "kickoff_date": dt_ko.strftime("%d/%m/%Y"),
            "day_bucket": day_bucket,
            "day_label": day_label,
            "minutes_to_kickoff": max(0, (kickoff_ts - eff_now) // 60),
        }
        if in_perim:
            tier1_queue.append(entry)
        else:
            extra_queue.append(entry)

    tier1_queue.sort(key=lambda x: (x["kickoff_ts"], x["league"], x["match_name"]))
    extra_queue.sort(key=lambda x: (x["kickoff_ts"], x["league"], x["match_name"]))
    rem = max(0, limit - len(tier1_queue))
    combined = tier1_queue + extra_queue[:rem]
    combined.sort(key=lambda x: (x["kickoff_ts"], 0 if x["in_perimeter"] else 1, x["league"], x["match_name"]))
    return combined, total_upcoming


# ─── Ciclo di Scansione Integrato ────────────────────────────────────────────

def scan_snapshots(
    snapshots: List[LiveMatchSnapshot],
    delta_tracker: RollingDeltaTracker,
    sniper: LiveMomentumSniper,
    cooldown: AlertCooldownRegistry,
    prematch_favs: Dict[str, Tuple[str, float]],
    ticket_labels: Dict[str, str],
    all_leagues: bool = False,
    team_filter: str = "",
    active_tickets: Optional[List[Dict[str, Any]]] = None,
    ticket_guard: Optional[TicketLiveGuard] = None,
    live_odds_book: Optional[Dict[str, NetwinLiveMatchOdds]] = None,
    min_odd: float = DEFAULT_MIN_LIVE_ODD,
    max_odd: float = DEFAULT_MAX_LIVE_ODD,
    strict_odds: bool = False,
    journal: Optional[RadarJournal] = None,
    min_prob_pct: float = 0.0,
    auto_book: bool = False,
    bankroll_eur: float = 200.0,
    double_pairer: Optional[LiveDoublePairer] = None,
) -> List[LiveRadarAlert]:
    """Processa gli snapshot live con Delta 15', 7 trigger tattici, Hedge/Partita Morta, filtro quote >= 1.50, Prob >= 70%, Doppia Live e prenotazione Netwin 1-click."""
    active_ids: Set[str] = set()
    fresh_alerts: List[LiveRadarAlert] = []
    team_kw = _norm(team_filter)
    guard = ticket_guard or TicketLiveGuard()

    for snap in snapshots:
        fid = snap.fixture_id or snap.match_name
        active_ids.add(fid)

        if not all_leagues and snap.league and not is_perimeter_league(snap.league):
            continue
        if team_kw and team_kw not in _norm(snap.match_name):
            continue

        if snap.pre_match_favorite == "EQUAL":
            fav_match = _match_lookup(snap.home_team, snap.away_team, prematch_favs)
            if fav_match is not None:
                snap.pre_match_favorite, snap.pre_match_odd_favorite = fav_match

        delta_tracker.record_and_enrich(snap)

        ticket_ctx = _match_lookup(snap.home_team, snap.away_team, ticket_labels) or ""
        raw_alerts = sniper.detect_tactical_alerts(snap, ticket_info=ticket_ctx)

        match_live_odds = find_match_live_odds(snap.home_team, snap.away_team, live_odds_book or {})

        # Trigger difensivi sui ticket attivi (Hedge ultima selezione + Partita Morta)
        if active_tickets:
            raw_alerts.extend(
                guard.evaluate_snapshot(
                    snap,
                    active_tickets,
                    live_book_odds=match_live_odds.markets if match_live_odds else None,
                )
            )

        # Filtro qualità probabilità minima (i trigger difensivi passano sempre)
        if min_prob_pct > 0:
            raw_alerts = [
                a for a in raw_alerts
                if a.trigger_code in ("HEDGE_LAST_SELECTION", "DEAD_MATCH_STOP")
                or a.estimated_probability_pct >= min_prob_pct
            ]

        # Filtro banda quote reali Netwin (default 1.50 - 2.30, no quote stracciate/sospese)
        band_alerts, odd_map = filter_alerts_by_live_odds_band(
            raw_alerts,
            match_live_odds,
            min_odd=min_odd,
            max_odd=max_odd,
            strict=strict_odds,
        )

        # Cooldown PRIMA della prenotazione: chiama reserveTicket SOLO su alert nuovi e promossi!
        new_for_match = cooldown.filter_new(band_alerts)
        for alert in new_for_match:
            aid = f"{alert.fixture_id}::{alert.trigger_code}::{alert.state_key or alert.minute}"
            live_odd = odd_map.get(aid)
            paired_double: Optional[LiveRadarAlert] = None

            if (
                match_live_odds is not None
                and match_live_odds.selections
                and alert.trigger_code not in ("HEDGE_LAST_SELECTION", "DEAD_MATCH_STOP")
                and alert.recommended_markets
            ):
                base_mkt = alert.recommended_markets[0].split(" @ ")[0].strip()
                q_found, mk_key = _match_quote_and_key(base_mkt, match_live_odds.markets)
                if mk_key and mk_key in match_live_odds.selections and q_found is not None and min_odd <= q_found <= max_odd:
                    meta = match_live_odds.selections[mk_key]
                    if auto_book:
                        stake_eur = max(2.0, round(bankroll_eur * min(0.03, max(0.01, alert.recommended_stake_pct)), 2))
                        code, _ = reserve_live_selection(meta, stake_eur=stake_eur)
                        if code:
                            alert.booking_code = code
                            alert.booking_odd = q_found

                    if double_pairer is not None:
                        dbl_stake = max(2.0, round(bankroll_eur * 0.02, 2))
                        paired_double = double_pairer.register_and_pair(
                            alert=alert,
                            home_team=snap.home_team,
                            away_team=snap.away_team,
                            market_key=mk_key,
                            market_label=base_mkt,
                            meta=meta,
                            live_book=live_odds_book or {},
                            min_odd=min_odd,
                            max_odd=max_odd,
                            auto_book=auto_book,
                            stake_eur=dbl_stake,
                        )

            if journal is not None:
                journal.record_alert(
                    alert,
                    home_team=snap.home_team,
                    away_team=snap.away_team,
                    live_odd=live_odd,
                )
            fresh_alerts.append(alert)

            if paired_double is not None:
                if journal is not None:
                    journal.record_alert(
                        paired_double,
                        home_team="",
                        away_team="",
                        live_odd=paired_double.booking_odd,
                    )
                fresh_alerts.append(paired_double)

    delta_tracker.prune(active_ids)
    cooldown.prune(active_ids)
    if double_pairer is not None:
        double_pairer.prune(active_ids)
    return fresh_alerts


def print_alert_console(alert: LiveRadarAlert, bankroll_eur: Optional[float]) -> None:
    stake_pct = min(0.03, alert.recommended_stake_pct)
    stake_txt = f"{stake_pct * 100:.1f}%"
    if bankroll_eur and bankroll_eur > 0 and stake_pct > 0:
        stake_txt += f" ({bankroll_eur * stake_pct:.2f} €)"
    elif stake_pct == 0:
        stake_txt = "0.00 € (STOP)"
    print("=" * 78)
    print(f"{alert.urgency} | {alert.title}")
    print(f"⚽ {alert.match_name} ({alert.league or 'Live'}) | {alert.minute}' | {alert.current_score}")
    print(f"📊 {alert.metrics_summary}")
    print(f"🎯 Mercati: {'  |  '.join(alert.recommended_markets)}")
    if alert.booking_code:
        odd_s = f" @ {alert.booking_odd:.2f}" if alert.booking_odd else ""
        print(f"🎟️ CODICE NETWIN: {alert.booking_code}{odd_s}")
    print(f"📈 Probabilità residua stimata: {alert.estimated_probability_pct:.1f}% | 💰 Stake: {stake_txt}")
    print(f"🧠 {alert.rationale}")
    if alert.ticket_context:
        print(f"🛡️ Ticket attivo: {alert.ticket_context}")


# ─── Modalità Simulazione Completa v2 ────────────────────────────────────────

def run_simulation(bankroll_eur: float, send_tg: bool, open_dashboard: bool, port: int) -> int:
    print("=" * 78)
    print("🧪 BAgent Live Radar v2 — SIMULAZIONE COMPLETA (5 MODULI)")
    print("=" * 78)
    tracker = RollingDeltaTracker(window_minutes=15)
    sniper = LiveMomentumSniper()
    cooldown = AlertCooldownRegistry()
    sim_journal = RadarJournal(journal_path=ROOT / "data" / "live_radar_sim_history.json", db_path=None)
    # Reset file simulazione per run pulito
    sim_journal._records.clear()

    commander = TelegramRadarCommander(TELEGRAM_TOKEN, TELEGRAM_CHAT_ID)

    # Baseline 15' prima per Pressione Finale
    tracker.record_and_enrich(
        LiveMatchSnapshot(
            fixture_id="sim_late", match_name="Tottenham vs Brighton", league="Inghilterra: Premier League",
            minute=60, home_team="Tottenham", away_team="Brighton", home_goals=1, away_goals=1,
            home_shots=7, away_shots=6, home_shots_on_target=3, away_shots_on_target=2,
            home_corners=3, away_corners=2, xg_home=0.95, xg_away=0.80,
        )
    )

    # Ticket attivi simulati per testare Hedge + Partita Morta
    sim_tickets = [
        {
            "id": "TICKET_CORE_1",
            "status": "OPEN",
            "stake_eur": 20.0,
            "total_odd": 4.20,
            "potential_payout": 84.0,
            "selections": [
                {"match": "Inter vs Como", "market": "1X + Over 1.5", "status": "WON"},
                {"match": "Benfica vs Sporting CP", "market": "1X", "status": "PENDING"},
            ],
        },
        {
            "id": "TICKET_GOL_2",
            "status": "OPEN",
            "stake_eur": 10.0,
            "total_odd": 3.10,
            "selections": [
                {"match": "Torino vs Genoa", "market": "Over 2.5 Gol", "status": "PENDING"},
            ],
        },
    ]

    # Quote live Netwin simulate (include quota stracciata 1.12 su Ajax che DEVE essere filtrata!)
    sim_live_book = {
        _norm("Everton vs Manchester City"): NetwinLiveMatchOdds(
            match_name="Everton vs Manchester City",
            home_team="Everton",
            away_team="Manchester City",
            markets={"X2 Live": 1.62, "Over 1.5 Gol": 1.44},
        ),
        _norm("Ajax vs Feyenoord"): NetwinLiveMatchOdds(
            match_name="Ajax vs Feyenoord",
            home_team="Ajax",
            away_team="Feyenoord",
            markets={"Over 0.5 Gol": 1.14, "Over 1.5 Gol": 1.85},  # 1.14 scartata, 1.85 tenuta!
        ),
    }

    scenarios = [
        LiveMatchSnapshot(
            fixture_id="sim_siege", match_name="Everton vs Manchester City", league="Inghilterra: Premier League",
            minute=38, home_team="Everton", away_team="Manchester City", home_goals=1, away_goals=0,
            home_shots=3, away_shots=11, home_shots_on_target=1, away_shots_on_target=4,
            home_corners=1, away_corners=6, xg_home=0.35, xg_away=1.35,
            pre_match_favorite="AWAY", pre_match_odd_favorite=1.52,
        ),
        LiveMatchSnapshot(
            fixture_id="sim_hedge", match_name="Benfica vs Sporting CP", league="Portogallo: Liga Portugal",
            minute=77, home_team="Benfica", away_team="Sporting CP", home_goals=2, away_goals=1,
            home_shots=12, away_shots=8, home_shots_on_target=5, away_shots_on_target=3,
            home_corners=5, away_corners=4, xg_home=1.70, xg_away=1.05,
        ),
        LiveMatchSnapshot(
            fixture_id="sim_ht00", match_name="Ajax vs Feyenoord", league="Olanda: Eredivisie",
            minute=45, home_team="Ajax", away_team="Feyenoord", home_goals=0, away_goals=0,
            home_shots=9, away_shots=7, home_shots_on_target=4, away_shots_on_target=2,
            home_corners=5, away_corners=3, xg_home=1.10, xg_away=0.72,
        ),
        LiveMatchSnapshot(
            fixture_id="sim_late", match_name="Tottenham vs Brighton", league="Inghilterra: Premier League",
            minute=75, home_team="Tottenham", away_team="Brighton", home_goals=1, away_goals=1,
            home_shots=12, away_shots=8, home_shots_on_target=5, away_shots_on_target=3,
            home_corners=6, away_corners=3, xg_home=1.80, xg_away=1.05,
        ),
        LiveMatchSnapshot(
            fixture_id="sim_dead", match_name="Torino vs Genoa", league="Italia: Serie A",
            minute=64, home_team="Torino", away_team="Genoa", home_goals=0, away_goals=0,
            home_shots=2, away_shots=2, home_shots_on_target=0, away_shots_on_target=1,
            home_corners=2, away_corners=1, xg_home=0.18, xg_away=0.15,
        ),
        # Partita chiusa 3-0 al 72' -> 0 alert
        LiveMatchSnapshot(
            fixture_id="sim_closed", match_name="Bayern Monaco vs Augsburg", league="Germania: Bundesliga",
            minute=72, home_team="Bayern Monaco", away_team="Augsburg", home_goals=3, away_goals=0,
            home_shots=19, away_shots=2, home_shots_on_target=8, away_shots_on_target=0,
            home_corners=9, away_corners=1, away_red_cards=1, xg_home=2.90, xg_away=0.20,
        ),
    ]

    alerts = scan_snapshots(
        scenarios,
        tracker,
        sniper,
        cooldown,
        {},
        {},
        all_leagues=False,
        active_tickets=sim_tickets,
        live_odds_book=sim_live_book,
        journal=sim_journal,
    )
    print(f"📡 Alert generati: {len(alerts)} (incl. filtro banda Netwin 1.35-2.10, Hedge & Partita Morta)\n")
    for alert in alerts:
        print_alert_console(alert, bankroll_eur)
        if send_tg:
            commander.send(alert.format_telegram_html(bankroll_eur))

    # Simula chiusura FT su 2 partite e verifica Hit Rate automatico
    settled = sim_journal.settle_finished_matches(
        [
            {"match_id": "sim_siege", "status_code": "3", "home_score": "1", "away_score": "2"},
            {"match_id": "sim_late", "status_code": "3", "home_score": "2", "away_score": "1"},
        ]
    )
    stats = sim_journal.compute_hit_rate_stats()
    print("\n" + "=" * 78)
    print(f"📊 TEST DIARIO FT: {len(settled)} chiusi | Hit Rate: {stats['hit_rate_pct']:.1f}% (✅{stats['won']} ❌{stats['lost']} ⏳{stats['pending']})")
    print("=" * 78)

    if open_dashboard:
        rt = RadarRuntimeState(
            bankroll_eur=bankroll_eur,
            cycle_count=1,
            last_scan_at=datetime.now().strftime("%H:%M:%S"),
            netwin_status="simulazione (2 gare)",
            total_live_flashscore=len(scenarios),
            live_in_scope=scenarios,
            warmup_signals=compute_warmup_signals(scenarios),
        )
        srv = start_dashboard_server(rt, sim_journal, port=port)
        print(f"🌐 Dashboard simulata attiva su http://localhost:{port} (CTRL+C per uscire)")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            srv.shutdown()
    return 0


# ─── Loop Principale ─────────────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="BAgent Live Radar v2 (Flashscore + Delta 15' + Netwin + Diario + Hedge + Telegram + Web)")
    parser.add_argument("--once", action="store_true", help="Esegue una sola scansione live ed esce.")
    parser.add_argument("--simulate", action="store_true", help="Simula tutti i 5 moduli offline.")
    parser.add_argument("--interval", type=int, default=45, help="Secondi tra due cicli di polling (default: 45).")
    parser.add_argument("--all-leagues", action="store_true", help="Include anche campionati fuori Perimetro Tier-1.")
    parser.add_argument("--team", type=str, default="", help="Filtra su una squadra specifica (es. 'Everton').")
    parser.add_argument(
        "--bankroll",
        type=float,
        default=float(os.getenv("BANKROLL_EUR", "200")),
        help="Bankroll in euro per lo stake live (max 3%%).",
    )
    parser.add_argument("--min-odd", type=float, default=DEFAULT_MIN_LIVE_ODD, help="Quota minima banda live (default 1.50).")
    parser.add_argument("--max-odd", type=float, default=DEFAULT_MAX_LIVE_ODD, help="Quota massima banda live (default 2.30).")
    parser.add_argument("--min-prob", type=float, default=70.0, help="Probabilità minima stimata per alert offensivi (default 70.0%%).")
    parser.add_argument("--strict-odds", action="store_true", help="Emette alert solo con quota live Netwin certificata in banda.")
    parser.add_argument("--no-auto-book", action="store_true", help="Disabilita la generazione automatica del codice prenotazione Netwin.")
    parser.add_argument("--double-window", type=int, default=300, help="Finestra in secondi per accoppiare 2 partite live in Doppia (default: 300s = 5 min).")
    parser.add_argument("--no-live-double", action="store_true", help="Disabilita l'accoppiamento automatico in Doppia Live (2 partite).")
    parser.add_argument("--dashboard", action="store_true", help="Avvia la dashboard web live in background.")
    parser.add_argument("--port", type=int, default=8765, help="Porta della dashboard web (default: 8765).")
    parser.add_argument("--no-telegram", action="store_true", help="Disabilita invio e polling comandi Telegram.")
    args = parser.parse_args(argv)

    send_tg = not args.no_telegram
    auto_book = not args.no_auto_book
    live_double_on = not args.no_live_double
    if args.simulate:
        return run_simulation(args.bankroll, send_tg=send_tg, open_dashboard=args.dashboard, port=args.port)

    engine = FlashscoreLiveEngine()
    delta_tracker = RollingDeltaTracker(window_minutes=15)
    sniper = LiveMomentumSniper()
    ticket_guard = TicketLiveGuard()
    cooldown = AlertCooldownRegistry(family_cooldown_minutes=20)
    double_pairer = LiveDoublePairer(window_sec=args.double_window)
    journal = RadarJournal()
    odds_provider = NetwinLiveOddsProvider()
    commander = TelegramRadarCommander(TELEGRAM_TOKEN if send_tg else "", TELEGRAM_CHAT_ID if send_tg else "")

    state = RadarRuntimeState(
        muted=False,
        all_leagues=args.all_leagues,
        strict_odds=args.strict_odds,
        bankroll_eur=args.bankroll,
        min_odd=args.min_odd,
        max_odd=args.max_odd,
        min_prob_pct=args.min_prob,
        auto_book=auto_book,
        live_double_enabled=live_double_on,
    )

    prematch_favs = load_prematch_favorites()
    active_tickets = load_active_tickets()
    ticket_labels = load_active_ticket_labels()

    dashboard_srv = None
    if args.dashboard and not args.once:
        dashboard_srv = start_dashboard_server(state, journal, port=args.port)

    scope_txt = "TUTTI I CAMPIONATI" if state.all_leagues else "PERIMETRO BAGENT (Tier-1 TV/VAR)"
    print("=" * 78)
    print(f"📡 BAgent Live Radar v2 ATTIVO — {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")
    print(f"🌍 Scope: {scope_txt} | ⏱ Polling: {args.interval}s | 💰 Bankroll: {state.bankroll_eur:.0f} € (max 3%)")
    print(f"🎯 Banda quote Netwin: {state.min_odd:.2f} – {state.max_odd:.2f} ({'STRICT' if state.strict_odds else 'soft'}) | Prob >= {state.min_prob_pct:.0f}% | Auto-Book: {'ON' if state.auto_book else 'OFF'} | Doppia Live ({args.double_window // 60}m): {'ON' if state.live_double_enabled else 'OFF'}")
    print(f"📊 Favorite pre-match: {len(prematch_favs)} | 🎟️ Ticket attivi: {len(active_tickets)}")
    print(f"📲 Telegram: {'ATTIVO (+ comandi /status /live /stats /mute)' if (send_tg and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID) else 'OFF (solo console)'}")
    if dashboard_srv is not None:
        print(f"🌐 Dashboard Web: http://localhost:{args.port}")
    print("=" * 78)

    if send_tg and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID and not args.once:
        commander.register_bot_commands()
        commander.send(
            f"📡 <b>BAgent Live Radar v2 ATTIVO</b>\n"
            f"🌍 Scope: {scope_txt}\n"
            f"⏱ Polling ogni {args.interval}s | Delta 15' | Banda Netwin {state.min_odd:.2f}-{state.max_odd:.2f} | Prob ≥ {state.min_prob_pct:.0f}%\n"
            f"🎟️ Auto-Prenotazione Netwin: <b>{'ATTIVA' if state.auto_book else 'OFF'}</b> | Doppia Live (finestra {args.double_window // 60} min): <b>{'ATTIVA' if state.live_double_enabled else 'OFF'}</b>\n"
            f"💰 Bankroll: {state.bankroll_eur:.0f} € (max 3% = {state.bankroll_eur * 0.03:.2f} €)\n"
            f"🎛️ Usa la <b>tastiera rapida</b> qui sotto o il pulsante <b>Menu (/)</b> — scrivi <code>/menu</code> per i toggle rapidi.",
            reply_markup=commander.build_reply_keyboard(),
        )

    tomorrow_cache_rows: List[Dict[str, Any]] = []
    day2_cache_rows: List[Dict[str, Any]] = []
    tomorrow_cache_ts: float = 0.0

    try:
        while True:
            state.cycle_count += 1
            now_s = datetime.now().strftime("%H:%M:%S")
            state.last_scan_at = now_s

            # 1. Gestione comandi Telegram interattivi
            if send_tg and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
                commander.poll_and_handle(state, journal)

            # 2. Scarico feed unico Flashscore (live + FT per settlement diario + coda 3 giorni: oggi, domani, dopodomani)
            try:
                feed_rows = engine.fetch_feed()
            except Exception as exc:
                print(f"[{now_s}] ⚠ Errore feed Flashscore: {exc}")
                feed_rows = []

            now_mono = time.time()
            if (now_mono - tomorrow_cache_ts) >= 300.0 or not tomorrow_cache_rows:
                try:
                    tomorrow_cache_rows = engine.fetch_feed_day(1)
                    day2_cache_rows = engine.fetch_feed_day(2)
                    tomorrow_cache_ts = now_mono
                except Exception:
                    pass

            # 3. Settlement automatico FT nel diario alert + notifica esito
            settled = journal.settle_finished_matches(feed_rows, stats_fetcher=engine.fetch_match_stats)
            for rec in settled:
                icon = "✅" if rec["status"] == "WON" else ("❌" if rec["status"] == "LOST" else "⚪")
                print(f"[{now_s}] {icon} ESITO FT DIARIO: {rec['match_name']} ({rec['final_score']}) | {rec['primary_market']} -> {rec['status']}")
                if send_tg and not state.muted:
                    s = journal.compute_hit_rate_stats(state.bankroll_eur)
                    commander.send(
                        f"{icon} <b>ESITO ALERT LIVE ({rec['status']})</b>\n"
                        f"⚽ {rec['match_name']} — Finale: <b>{rec['final_score']}</b>\n"
                        f"🎯 {rec['primary_market']} (<code>{rec['trigger_code']}</code>)\n"
                        f"📊 Hit Rate aggiornato: <b>{s['hit_rate_pct']:.1f}%</b> (✅{s['won']} ❌{s['lost']})"
                    )

            # 4. Arricchimento telemetria df_st_1_ solo per partite in scope
            in_scope, total_live = _snapshots_from_feed_rows(
                engine,
                feed_rows,
                all_leagues=state.all_leagues,
                team_filter=args.team,
            )

            # 5. Quote live Netwin (con backoff su 403 se fuori Italia)
            live_book = odds_provider.fetch_live_book()
            state.netwin_status = odds_provider.last_status
            state.live_odds_book = live_book

            # 6. Scansione completa (Delta 15' + 7 trigger + Hedge/Partita Morta + Filtro >=1.50 & >=70% + Auto-Book + Doppia Live + Diario)
            active_tickets = load_active_tickets()
            ticket_labels = load_active_ticket_labels()
            alerts = scan_snapshots(
                snapshots=in_scope,
                delta_tracker=delta_tracker,
                sniper=sniper,
                cooldown=cooldown,
                prematch_favs=prematch_favs,
                ticket_labels=ticket_labels,
                all_leagues=state.all_leagues,
                team_filter=args.team,
                active_tickets=active_tickets,
                ticket_guard=ticket_guard,
                live_odds_book=live_book,
                min_odd=state.min_odd,
                max_odd=state.max_odd,
                strict_odds=state.strict_odds,
                journal=journal,
                min_prob_pct=state.min_prob_pct,
                auto_book=state.auto_book,
                bankroll_eur=state.bankroll_eur,
                double_pairer=(double_pairer if state.live_double_enabled else None),
            )

            # 7. Aggiorna stato per Telegram /live e Dashboard Web (incluse partite in coda 3 giorni: oggi, domani, dopodomani)
            upcoming_queue, total_upcoming = _extract_upcoming_queue(
                feed_rows_today=feed_rows,
                feed_rows_tomorrow=tomorrow_cache_rows,
                feed_rows_day2=day2_cache_rows,
                team_filter=args.team,
            )
            state.total_live_flashscore = total_live
            state.live_in_scope = in_scope
            state.warmup_signals = compute_warmup_signals(in_scope)
            state.upcoming_queue = upcoming_queue
            state.total_upcoming_flashscore = total_upcoming

            print(
                f"[{now_s}] Ciclo #{state.cycle_count} — Live: {total_live} | In scope: {len(in_scope)} | "
                f"In coda: {total_upcoming} | Warmup: {len(state.warmup_signals)} | Nuovi alert: {len(alerts)} | Netwin: {state.netwin_status}"
            )
            for alert in alerts:
                print_alert_console(alert, state.bankroll_eur)
                if send_tg and not state.muted:
                    commander.send(alert.format_telegram_html(state.bankroll_eur))

            if args.once:
                break
            wait_total = max(15, args.interval)
            deadline = time.time() + wait_total
            while time.time() < deadline:
                if send_tg and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
                    commander.poll_and_handle(state, journal)
                remaining = deadline - time.time()
                if remaining > 0:
                    time.sleep(min(2.0, remaining))
    finally:
        if dashboard_srv is not None:
            dashboard_srv.shutdown()

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nRadar live fermato.")
