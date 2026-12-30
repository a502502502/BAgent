"""
services/live/live_momentum_sniper.py — In-Play Real-Time Momentum Engine & Sniper (Regola #65).

Analizza in tempo reale minute-by-minute il flusso tattico delle partite in corso:
- Valuta le quote live rispetto alla matrice residua (scan / evaluate_live_match);
- Traccia il delta degli ultimi 15 minuti su tiri e corner (RollingDeltaTracker);
- Intercetta i 7 trigger tattici ad alto valore statistico (Assedio Favorita,
  Espulsione a partita aperta, 0-0 HT alto volume, Pressione finale 15',
  Anomalia xG live, Tensione cartellini, Gol precoce con risposta balistica);
- Applica filtri anti-rumore (partite chiuse >=2 gol dopo il 65', leghe nordiche
  pulite sui cartellini, cooldown per partita/trigger, quote sospese);
- Formatta alert Telegram HTML pronti con stake suggerito (max 3% bankroll).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from html import escape as _html_escape
from typing import Deque, Dict, List, Optional, Set, Tuple

from services.football.sixth_sense.lambda_context import MatchContext
from services.live.live_in_play_engine import (
    LiveSweetSpot,
    PricedLiveMarket,
    ResidualState,
    price_live_market,
    project_residual,
    scan_live_book,
)

MAX_LIVE_STAKE_PCT = 0.03

CLEAN_CARD_LEAGUE_KEYWORDS: Tuple[str, ...] = (
    "norway",
    "norvegia",
    "eliteserien",
    "austria",
    "sweden",
    "svezia",
    "allsvenskan",
    "denmark",
    "danimarca",
    "superliga",
    "finland",
    "finlandia",
    "veikkausliiga",
    "iceland",
    "islanda",
)


def is_clean_card_league(league: str) -> bool:
    """Restituisce True per campionati nordici/austriaci puliti dove i cartellini Over sono vietati."""
    low = (league or "").lower()
    return any(kw in low for kw in CLEAN_CARD_LEAGUE_KEYWORDS)


@dataclass
class LiveMatchSnapshot:
    fixture_id: str
    match_name: str
    minute: int
    home_team: str
    away_team: str
    home_goals: int
    away_goals: int
    home_shots: int = 0
    away_shots: int = 0
    home_shots_on_target: int = 0
    away_shots_on_target: int = 0
    home_corners: int = 0
    away_corners: int = 0
    home_yellow_cards: int = 0
    away_yellow_cards: int = 0
    home_red_cards: int = 0
    away_red_cards: int = 0
    pre_match_favorite: str = "EQUAL"  # 'HOME', 'AWAY', 'EQUAL'
    pre_match_odd_favorite: float = 1.60
    xg_home: Optional[float] = None
    xg_away: Optional[float] = None
    stoppage: int = 4
    odds_suspended: bool = False
    ht_home_goals: Optional[int] = None
    ht_away_goals: Optional[int] = None
    corner_avg_home: Optional[float] = None
    corner_avg_away: Optional[float] = None
    recent_shots_home: Optional[int] = None
    recent_shots_away: Optional[int] = None
    # Estensioni radar live (tutti opzionali per retrocompatibilità totale)
    league: str = ""
    recent_corners_home: Optional[int] = None
    recent_corners_away: Optional[int] = None
    home_fouls: int = 0
    away_fouls: int = 0
    pre_match_xg_home: Optional[float] = None
    pre_match_xg_away: Optional[float] = None


@dataclass
class LiveSnipeSignal:
    fixture_id: str
    match_name: str
    trigger_type: str
    minute: int
    current_score: str
    market_to_bet_now: str
    urgency_level: str               # "🚨 ENTRA ORA (SUBITO)", "⚡ FINESTRA 3 MIN", "👀 MONITORARE"
    real_probability_pct: float
    target_odds_range: str
    tactical_rationale: str
    netwin_category_path: str
    recommended_stake_pct: float = 0.03  # max 3% del bankroll per sniping in-play
    exact_selection: str = ""        # Stringa già parsabile da parse_netwin_selection
    ticket_context: str = ""         # Contesto ticket utente
    book_odd: float = 0.0
    fair_odd: float = 0.0
    edge: float = 0.0


@dataclass
class LiveRadarAlert:
    """Segnale tattico live pronto per console e Telegram (mercati asimmetrici, stake <= 3%)."""

    fixture_id: str
    match_name: str
    league: str
    minute: int
    current_score: str
    trigger_code: str
    title: str
    urgency: str
    recommended_markets: List[str]
    estimated_probability_pct: float
    recommended_stake_pct: float
    metrics_summary: str
    rationale: str
    state_key: str = ""
    ticket_context: str = ""
    netwin_url: str = "https://www.netwin.it/scommesse/live"
    booking_code: str = ""
    booking_odd: Optional[float] = None

    def format_telegram_html(self, bankroll_eur: Optional[float] = None) -> str:
        stake_pct = min(MAX_LIVE_STAKE_PCT, max(0.01, self.recommended_stake_pct))
        stake_line = f"{stake_pct * 100:.1f}% bankroll (max 3%)"
        if bankroll_eur is not None and bankroll_eur > 0:
            eur = round(bankroll_eur * stake_pct, 2)
            stake_line = f"{eur:.2f} € ({stake_pct * 100:.1f}% su {bankroll_eur:.0f} €)"

        markets_block = "\n".join(f"• <b>{_html_escape(m)}</b>" for m in self.recommended_markets)
        league_txt = f" ({_html_escape(self.league)})" if self.league else ""
        booking_line = ""
        if self.booking_code:
            odd_str = f" @ {self.booking_odd:.2f}" if self.booking_odd else ""
            booking_line = f"\n🎟️ <b>CODICE NETWIN: <code>{_html_escape(self.booking_code)}</code></b>{odd_str}"
        ticket_line = (
            f"\n🛡️ <b>Ticket attivo:</b> {_html_escape(self.ticket_context)}"
            if self.ticket_context
            else ""
        )
        return (
            f"{self.urgency} — <b>{_html_escape(self.title)}</b>\n"
            f"⚽ <b>{_html_escape(self.match_name)}</b>{league_txt}\n"
            f"⏱ <b>{self.minute}'</b> | Punteggio: <b>{_html_escape(self.current_score)}</b>\n"
            f"📊 {_html_escape(self.metrics_summary)}\n\n"
            f"🎯 <b>Mercati asimmetrici consigliati:</b>\n{markets_block}"
            f"{booking_line}\n"
            f"📈 Probabilità residua stimata: <b>{self.estimated_probability_pct:.1f}%</b>\n"
            f"💰 Stake live suggerito: <b>{stake_line}</b>\n"
            f"🧠 <i>{_html_escape(self.rationale)}</i>"
            f"{ticket_line}\n"
            f"🔗 <a href=\"{self.netwin_url}\">Apri Netwin Live</a>"
        )


@dataclass(frozen=True)
class _TelemetrySample:
    minute: int
    home_shots: int
    away_shots: int
    home_corners: int
    away_corners: int
    home_cards: int
    away_cards: int


class RollingDeltaTracker:
    """
    Traccia la serie storica minuto-per-minuto di ogni match live per calcolare
    il delta reale negli ultimi `window_minutes` (default 15') su tiri e corner.
    """

    def __init__(self, window_minutes: int = 15, min_span_minutes: int = 5, max_samples: int = 40):
        self.window_minutes = max(5, int(window_minutes))
        self.min_span_minutes = max(1, int(min_span_minutes))
        self.max_samples = max(10, int(max_samples))
        self._history: Dict[str, Deque[_TelemetrySample]] = {}

    def record_and_enrich(self, snapshot: LiveMatchSnapshot) -> LiveMatchSnapshot:
        """Registra lo snapshot corrente e valorizza recent_shots_* e recent_corners_* sul delta recente."""
        fid = snapshot.fixture_id or snapshot.match_name
        sample = _TelemetrySample(
            minute=max(0, int(snapshot.minute)),
            home_shots=max(0, int(snapshot.home_shots)),
            away_shots=max(0, int(snapshot.away_shots)),
            home_corners=max(0, int(snapshot.home_corners)),
            away_corners=max(0, int(snapshot.away_corners)),
            home_cards=max(0, int(snapshot.home_yellow_cards + snapshot.home_red_cards)),
            away_cards=max(0, int(snapshot.away_yellow_cards + snapshot.away_red_cards)),
        )
        dq = self._history.setdefault(fid, deque(maxlen=self.max_samples))

        if dq and dq[-1].minute == sample.minute:
            dq[-1] = sample
        elif dq and sample.minute < dq[-1].minute:
            # Reset in caso di riavvio/cambio partita sullo stesso id
            dq.clear()
            dq.append(sample)
        else:
            dq.append(sample)

        base = self._find_baseline(dq, sample.minute)
        if base is not None:
            snapshot.recent_shots_home = max(0, sample.home_shots - base.home_shots)
            snapshot.recent_shots_away = max(0, sample.away_shots - base.away_shots)
            snapshot.recent_corners_home = max(0, sample.home_corners - base.home_corners)
            snapshot.recent_corners_away = max(0, sample.away_corners - base.away_corners)

        return snapshot

    def _find_baseline(self, dq: Deque[_TelemetrySample], current_minute: int) -> Optional[_TelemetrySample]:
        if len(dq) < 2:
            return None
        target_min = current_minute - self.window_minutes
        # Preferisci il campione più recente con minute <= current_minute - window_minutes
        candidates = [s for s in dq if s.minute <= target_min]
        if candidates:
            return candidates[-1]
        # Altrimenti usa il campione più vecchio se copre almeno min_span_minutes
        oldest = dq[0]
        if current_minute - oldest.minute >= self.min_span_minutes:
            return oldest
        return None

    def prune(self, active_fixture_ids: Set[str]) -> None:
        stale = [fid for fid in self._history if fid not in active_fixture_ids]
        for fid in stale:
            del self._history[fid]


class AlertCooldownRegistry:
    """Deduplica gli alert live per (partita, trigger, state_key) e famiglia mercato (anti-doppioni)."""

    def __init__(self, family_cooldown_minutes: int = 20):
        self._emitted: Set[Tuple[str, str, str]] = set()
        self._family_last_minute: Dict[Tuple[str, str], int] = {}
        self.family_cooldown_minutes = max(0, int(family_cooldown_minutes))

    @staticmethod
    def _family_for(alert: LiveRadarAlert) -> str:
        if alert.trigger_code in ("HEDGE_LAST_SELECTION", "DEAD_MATCH_STOP"):
            return f"DEFENSE::{alert.trigger_code}"
        if alert.trigger_code == "CARD_TENSION":
            return "CARDS"
        return "GOALS"

    def should_emit(self, alert: LiveRadarAlert) -> bool:
        key = (alert.fixture_id, alert.trigger_code, alert.state_key)
        if key in self._emitted:
            return False
        if self.family_cooldown_minutes > 0:
            fam_key = (alert.fixture_id, self._family_for(alert))
            last_min = self._family_last_minute.get(fam_key)
            if last_min is not None and abs(int(alert.minute) - last_min) < self.family_cooldown_minutes:
                return False
        return True

    def mark_emitted(self, alert: LiveRadarAlert) -> None:
        self._emitted.add((alert.fixture_id, alert.trigger_code, alert.state_key))
        self._family_last_minute[(alert.fixture_id, self._family_for(alert))] = int(alert.minute)

    def filter_new(self, alerts: List[LiveRadarAlert]) -> List[LiveRadarAlert]:
        fresh: List[LiveRadarAlert] = []
        for a in alerts:
            if self.should_emit(a):
                self.mark_emitted(a)
                fresh.append(a)
        return fresh

    def prune(self, active_fixture_ids: Set[str]) -> None:
        self._emitted = {k for k in self._emitted if k[0] in active_fixture_ids}
        self._family_last_minute = {k: v for k, v in self._family_last_minute.items() if k[0] in active_fixture_ids}


class LiveMomentumSniper:
    """
    Sentinel di Sniping In-Play per BAgent.
    - `evaluate_live_match` / `scan`: prezza le quote reali bookmaker sulla matrice residua.
    - `detect_tactical_alerts`: rileva i 7 trigger tattici live + filtri anti-rumore per Telegram.
    """

    MIN_SNIPE_PROBABILITY = 0.72

    def __init__(self, spot: LiveSweetSpot | None = None):
        self.spot = spot or LiveSweetSpot()

    def evaluate_live_match(
        self,
        snapshot: LiveMatchSnapshot,
        ticket_info: str = "",
        book_odds: Optional[Dict[str, float]] = None,
        context: MatchContext | None = None,
        suspended_markets: Optional[set[str]] = None,
    ) -> Optional[LiveSnipeSignal]:
        """Il migliore mercato live che passa il filtro. Senza quota non inventa un segnale."""
        found = self.scan(snapshot, book_odds, ticket_info, context, suspended_markets)
        return found[0] if found else None

    def scan(
        self,
        snapshot: LiveMatchSnapshot,
        book_odds: Optional[Dict[str, float]] = None,
        ticket_info: str = "",
        context: MatchContext | None = None,
        suspended_markets: Optional[set[str]] = None,
    ) -> List[LiveSnipeSignal]:
        state = _state_from_snapshot(snapshot, context)
        priced, _rejected = scan_live_book(
            state,
            book_odds,
            home_goals=snapshot.home_goals,
            away_goals=snapshot.away_goals,
            home_corners=snapshot.home_corners,
            away_corners=snapshot.away_corners,
            second_half_goals=_second_half_goals(snapshot),
            suspended=snapshot.odds_suspended,
            suspended_markets=suspended_markets,
            spot=self.spot,
        )
        return [_signal(snapshot, item, ticket_info) for item in priced]

    def detect_tactical_alerts(
        self,
        snapshot: LiveMatchSnapshot,
        context: MatchContext | None = None,
        ticket_info: str = "",
    ) -> List[LiveRadarAlert]:
        """
        Rileva gli eventi live tattici più interessanti da segnalare su Telegram
        applicando i filtri anti-rumore e la matrice di probabilità residua.
        """
        if snapshot.odds_suspended or snapshot.minute <= 0:
            return []

        goal_diff = abs(snapshot.home_goals - snapshot.away_goals)
        total_goals = snapshot.home_goals + snapshot.away_goals
        total_shots = snapshot.home_shots + snapshot.away_shots
        total_sot = snapshot.home_shots_on_target + snapshot.away_shots_on_target
        total_corners = snapshot.home_corners + snapshot.away_corners
        total_cards = (
            snapshot.home_yellow_cards
            + snapshot.away_yellow_cards
            + snapshot.home_red_cards
            + snapshot.away_red_cards
        )
        total_fouls = snapshot.home_fouls + snapshot.away_fouls

        # Filtro anti-rumore #1: partita chiusa (>= 2 gol di scarto dal 65' in poi)
        if goal_diff >= 2 and snapshot.minute >= 65:
            return []

        state = _radar_residual_state(snapshot, context)
        score_str = f"{snapshot.home_goals}-{snapshot.away_goals}"
        alerts: List[LiveRadarAlert] = []

        delta_shots = _combined_delta(snapshot.recent_shots_home, snapshot.recent_shots_away)
        delta_corners = _combined_delta(snapshot.recent_corners_home, snapshot.recent_corners_away)
        base_metrics = _format_metrics(snapshot, delta_shots, delta_corners)

        # ── TRIGGER 1: ASSEDIO FAVORITA SOTTO (12'–78') ──────────────────────
        if 12 <= snapshot.minute <= 78 and snapshot.pre_match_odd_favorite <= 1.60:
            home_fav_trailing = (
                snapshot.pre_match_favorite == "HOME"
                and snapshot.home_goals < snapshot.away_goals
                and goal_diff == 1
            )
            away_fav_trailing = (
                snapshot.pre_match_favorite == "AWAY"
                and snapshot.away_goals < snapshot.home_goals
                and goal_diff == 1
            )
            if home_fav_trailing or away_fav_trailing:
                fav_team = snapshot.home_team if home_fav_trailing else snapshot.away_team
                dog_team = snapshot.away_team if home_fav_trailing else snapshot.home_team
                dc_pick = "1X Live" if home_fav_trailing else "X2 Live"
                fav_corners = snapshot.home_corners if home_fav_trailing else snapshot.away_corners
                proj_c = state.corner_remaining_home if home_fav_trailing else state.corner_remaining_away
                corner_line = round(fav_corners + max(1.5, proj_c * 0.65) - 0.5) + 0.5
                p_dc = price_live_market(
                    state,
                    "1X" if home_fav_trailing else "X2",
                    home_goals=snapshot.home_goals,
                    away_goals=snapshot.away_goals,
                )
                p_over = price_live_market(
                    state,
                    f"Over {total_goals + 0.5}",
                    home_goals=snapshot.home_goals,
                    away_goals=snapshot.away_goals,
                )
                best_p = max(p_dc or 0.0, p_over or 0.0, 0.65)
                mkts = [
                    f"Over {corner_line:.1f} Corner {fav_team}",
                    f"Over {total_goals + 0.5} Gol",
                    f"{dc_pick} ({fav_team})",
                ]
                if not is_clean_card_league(snapshot.league):
                    mkts.append(f"Cartellini {dog_team} (ostruzionismo)")
                alerts.append(
                    LiveRadarAlert(
                        fixture_id=snapshot.fixture_id,
                        match_name=snapshot.match_name,
                        league=snapshot.league,
                        minute=snapshot.minute,
                        current_score=score_str,
                        trigger_code="SIEGE_UNDERDOG_LEAD",
                        title="ASSEDIO FAVORITA IN SVANTAGGIO",
                        urgency="🚨 ENTRA ORA",
                        recommended_markets=mkts,
                        estimated_probability_pct=round(best_p * 100.0, 1),
                        recommended_stake_pct=_stake_for_prob(best_p),
                        metrics_summary=base_metrics,
                        rationale=(
                            f"Favorita pre-match ({fav_team}, @{snapshot.pre_match_odd_favorite:.2f}) sotto di 1 gol "
                            f"al {snapshot.minute}': attesa pressione su corner ({proj_c:.1f} residui stimati) e gol."
                        ),
                        state_key=score_str,
                        ticket_context=ticket_info,
                    )
                )

        # ── TRIGGER 2: ESPULSIONE A PARTITA APERTA (15'–75') ─────────────────
        if 15 <= snapshot.minute <= 75 and snapshot.home_red_cards != snapshot.away_red_cards and goal_diff <= 1:
            home_adv = snapshot.away_red_cards > snapshot.home_red_cards
            adv_team = snapshot.home_team if home_adv else snapshot.away_team
            red_team = snapshot.away_team if home_adv else snapshot.home_team
            dc_pick = "1X" if home_adv else "X2"
            p_over = price_live_market(
                state,
                f"Over {total_goals + 0.5}",
                home_goals=snapshot.home_goals,
                away_goals=snapshot.away_goals,
            ) or 0.68
            p_dc = price_live_market(
                state,
                dc_pick,
                home_goals=snapshot.home_goals,
                away_goals=snapshot.away_goals,
            ) or 0.70
            adv_corners = snapshot.home_corners if home_adv else snapshot.away_corners
            proj_c = state.corner_remaining_home if home_adv else state.corner_remaining_away
            corner_line = round(adv_corners + max(1.5, proj_c * 0.65) - 0.5) + 0.5
            best_p = max(p_over, p_dc)
            alerts.append(
                LiveRadarAlert(
                    fixture_id=snapshot.fixture_id,
                    match_name=snapshot.match_name,
                    league=snapshot.league,
                    minute=snapshot.minute,
                    current_score=score_str,
                    trigger_code="RED_CARD_OPEN_GAME",
                    title="ESPULSIONE A PARTITA APERTA",
                    urgency="🚨 ENTRA ORA",
                    recommended_markets=[
                        f"{dc_pick} Live ({adv_team})",
                        f"Over {total_goals + 0.5} Gol",
                        f"Over {corner_line:.1f} Corner {adv_team}",
                    ],
                    estimated_probability_pct=round(best_p * 100.0, 1),
                    recommended_stake_pct=_stake_for_prob(best_p),
                    metrics_summary=base_metrics,
                    rationale=(
                        f"{red_team} in inferiorità numerica con scarto <= 1 gol al {snapshot.minute}': "
                        f"squilibrio strutturale pro {adv_team} su possesso, corner e gol residui."
                    ),
                    state_key=f"{snapshot.home_red_cards}-{snapshot.away_red_cards}",
                    ticket_context=ticket_info,
                )
            )

        # ── TRIGGER 3: 0-0 INTERVALLO CON ALTO VOLUME (44'–52') ──────────────
        live_xg_total = (snapshot.xg_home or 0.0) + (snapshot.xg_away or 0.0)
        if 44 <= snapshot.minute <= 52 and total_goals == 0 and total_shots >= 12 and (total_sot >= 4 or live_xg_total >= 1.30):
            p_o05 = price_live_market(state, "Over 0.5", home_goals=0, away_goals=0) or 0.78
            p_mg = price_live_market(
                state, "MultiGol 1-3 2° Tempo", home_goals=0, away_goals=0, second_half_goals=0
            ) or 0.72
            best_p = max(p_o05, p_mg)
            alerts.append(
                LiveRadarAlert(
                    fixture_id=snapshot.fixture_id,
                    match_name=snapshot.match_name,
                    league=snapshot.league,
                    minute=snapshot.minute,
                    current_score=score_str,
                    trigger_code="HT_0_0_HIGH_VOLUME",
                    title="0-0 INTERVALLO AD ALTO VOLUME",
                    urgency="⚡ FINESTRA 3-5 MIN",
                    recommended_markets=[
                        "Over 0.5 Gol",
                        "MultiGol 1-3 2° Tempo",
                        "Over 1.5 Gol (se quota > 2.00)",
                    ],
                    estimated_probability_pct=round(best_p * 100.0, 1),
                    recommended_stake_pct=_stake_for_prob(best_p),
                    metrics_summary=base_metrics,
                    rationale=(
                        f"Tabellino bloccato sullo 0-0 ma ritmo alto ({total_shots} tiri, {total_sot} in porta"
                        + (f", xG live {live_xg_total:.2f}" if live_xg_total > 0 else "")
                        + "): forte probabilità di sblocco nella ripresa."
                    ),
                    ticket_context=ticket_info,
                )
            )

        # ── TRIGGER 4: PRESSIONE FINALE / DELTA 15' (68'–85') ────────────────
        if 68 <= snapshot.minute <= 85 and goal_diff <= 1:
            has_delta_pressure = (
                delta_shots is not None
                and delta_shots >= 5
                and (delta_corners is None or delta_corners >= 2 or total_corners >= 8)
            )
            has_cumulative_fallback = (
                delta_shots is None and total_sot >= 8 and total_shots >= 18 and total_corners >= 8
            )
            if has_delta_pressure or has_cumulative_fallback:
                p_over = price_live_market(
                    state,
                    f"Over {total_goals + 0.5}",
                    home_goals=snapshot.home_goals,
                    away_goals=snapshot.away_goals,
                ) or 0.58
                p_corn = price_live_market(
                    state,
                    f"Over {total_corners + 1.5} Corner",
                    home_goals=snapshot.home_goals,
                    away_goals=snapshot.away_goals,
                    home_corners=snapshot.home_corners,
                    away_corners=snapshot.away_corners,
                ) or 0.64
                best_p = max(p_over, p_corn)
                delta_txt = (
                    f"{delta_shots} tiri e {delta_corners or 0} corner negli ultimi 15'"
                    if delta_shots is not None
                    else f"{total_shots} tiri ({total_sot} in porta) e {total_corners} corner totali"
                )
                alerts.append(
                    LiveRadarAlert(
                        fixture_id=snapshot.fixture_id,
                        match_name=snapshot.match_name,
                        league=snapshot.league,
                        minute=snapshot.minute,
                        current_score=score_str,
                        trigger_code="LATE_PRESSURE_15M",
                        title="PRESSIONE FINALE (PICCO ULTIMI 15')",
                        urgency="🚨 ENTRA ORA",
                        recommended_markets=[
                            f"Over {total_goals + 0.5} Gol",
                            f"Over {total_corners + 1.5} Corner Totali",
                        ],
                        estimated_probability_pct=round(best_p * 100.0, 1),
                        recommended_stake_pct=_stake_for_prob(best_p, cap=0.025),
                        metrics_summary=base_metrics,
                        rationale=f"Risultato in bilico al {snapshot.minute}' con spinta certificata: {delta_txt}.",
                        state_key=score_str,
                        ticket_context=ticket_info,
                    )
                )

        # ── TRIGGER 5: ANOMALIA xG LIVE — TANTI TIRI, ZERO GOL (55'–76') ─────
        if 55 <= snapshot.minute <= 76 and goal_diff <= 1:
            home_under = (
                snapshot.home_goals == 0
                and ((snapshot.xg_home or 0.0) >= 1.55 or snapshot.home_shots_on_target >= 6)
            )
            away_under = (
                snapshot.away_goals == 0
                and ((snapshot.xg_away or 0.0) >= 1.55 or snapshot.away_shots_on_target >= 6)
            )
            if home_under or away_under:
                team = snapshot.home_team if home_under else snapshot.away_team
                xg_val = (snapshot.xg_home or 0.0) if home_under else (snapshot.xg_away or 0.0)
                sot_val = snapshot.home_shots_on_target if home_under else snapshot.away_shots_on_target
                p_over = price_live_market(
                    state,
                    f"Over {total_goals + 0.5}",
                    home_goals=snapshot.home_goals,
                    away_goals=snapshot.away_goals,
                ) or 0.70
                alerts.append(
                    LiveRadarAlert(
                        fixture_id=snapshot.fixture_id,
                        match_name=snapshot.match_name,
                        league=snapshot.league,
                        minute=snapshot.minute,
                        current_score=score_str,
                        trigger_code="XG_UNDERPERFORMANCE",
                        title="ANOMALIA xG LIVE (ZERO GOL SU ALTO VOLUME)",
                        urgency="⚡ FINESTRA 3-5 MIN",
                        recommended_markets=[
                            f"Over 0.5 Gol {team}",
                            f"Over {total_goals + 0.5} Gol",
                        ],
                        estimated_probability_pct=round(p_over * 100.0, 1),
                        recommended_stake_pct=_stake_for_prob(p_over),
                        metrics_summary=base_metrics,
                        rationale=(
                            f"{team} ancora a secco al {snapshot.minute}' nonostante "
                            f"{sot_val} tiri in porta"
                            + (f" e {xg_val:.2f} xG live" if xg_val > 0 else "")
                            + ": forte regressione attesa verso il gol."
                        ),
                        ticket_context=ticket_info,
                    )
                )

        # ── TRIGGER 6: TENSIONE CARTELLINI (55'–78') ─────────────────────────
        if (
            55 <= snapshot.minute <= 78
            and goal_diff <= 1
            and total_cards >= 4
            and not is_clean_card_league(snapshot.league)
            and (total_fouls == 0 or total_fouls >= 18)
        ):
            # Proiezione Poisson semplice sui cartellini residui (ritmo aumentato nel finale)
            rem_ratio = max(0.15, (94 - snapshot.minute) / max(1, snapshot.minute))
            exp_more_cards = total_cards * rem_ratio * 1.25
            # P(X >= 2) per Poisson(exp_more_cards)
            import math
            p_two_more = 1.0 - math.exp(-exp_more_cards) * (1.0 + exp_more_cards)
            alerts.append(
                LiveRadarAlert(
                    fixture_id=snapshot.fixture_id,
                    match_name=snapshot.match_name,
                    league=snapshot.league,
                    minute=snapshot.minute,
                    current_score=score_str,
                    trigger_code="CARD_TENSION",
                    title="TENSIONE DISCIPLINARE (CARTELLINI LIVE)",
                    urgency="⚡ FINESTRA 3-5 MIN",
                    recommended_markets=[
                        f"Over {total_cards + 1.5} Cartellini Totali",
                    ],
                    estimated_probability_pct=round(min(88.0, max(55.0, p_two_more * 100.0)), 1),
                    recommended_stake_pct=_stake_for_prob(p_two_more, cap=0.025),
                    metrics_summary=base_metrics,
                    rationale=(
                        f"Già {total_cards} cartellini al {snapshot.minute}' con partita in bilico"
                        + (f" e {total_fouls} falli totali" if total_fouls > 0 else "")
                        + ": ritmo disciplinare da finale caldo."
                    ),
                    ticket_context=ticket_info,
                )
            )

        # ── TRIGGER 7: GOL PRECOCE + RISPOSTA BALISTICA (15'–30') ────────────
        if 15 <= snapshot.minute <= 30 and total_goals == 1:
            trailing_sot = (
                snapshot.away_shots_on_target if snapshot.home_goals > snapshot.away_goals
                else snapshot.home_shots_on_target
            )
            if trailing_sot >= 2 or total_shots >= 8:
                p_o15 = price_live_market(
                    state, "Over 1.5", home_goals=snapshot.home_goals, away_goals=snapshot.away_goals
                ) or 0.80
                p_gg = price_live_market(
                    state, "Gol", home_goals=snapshot.home_goals, away_goals=snapshot.away_goals
                ) or 0.65
                alerts.append(
                    LiveRadarAlert(
                        fixture_id=snapshot.fixture_id,
                        match_name=snapshot.match_name,
                        league=snapshot.league,
                        minute=snapshot.minute,
                        current_score=score_str,
                        trigger_code="EARLY_BREAKOUT",
                        title="GOL PRECOCE CON PARTITA APERTA",
                        urgency="👀 MONITORA",
                        recommended_markets=[
                            "Over 1.5 Gol (solo se quota >= 1.25)",
                            "Gol (GG)",
                            "MultiGol 2-5",
                        ],
                        estimated_probability_pct=round(max(p_o15, p_gg) * 100.0, 1),
                        recommended_stake_pct=_stake_for_prob(max(p_o15, p_gg), cap=0.02),
                        metrics_summary=base_metrics,
                        rationale=(
                            f"Match già sbloccato entro il {snapshot.minute}' con risposta immediata "
                            f"({total_shots} tiri totali, {trailing_sot} SOT di chi insegue)."
                        ),
                        ticket_context=ticket_info,
                    )
                )

        return alerts


def _combined_delta(home_val: Optional[int], away_val: Optional[int]) -> Optional[int]:
    if home_val is None and away_val is None:
        return None
    return max(0, home_val or 0) + max(0, away_val or 0)


def _format_metrics(
    snapshot: LiveMatchSnapshot,
    delta_shots: Optional[int],
    delta_corners: Optional[int],
) -> str:
    parts = [
        f"Tiri {snapshot.home_shots}-{snapshot.away_shots} (SOT {snapshot.home_shots_on_target}-{snapshot.away_shots_on_target})",
        f"Corner {snapshot.home_corners}-{snapshot.away_corners}",
    ]
    if delta_shots is not None:
        c_txt = f", +{delta_corners} corner" if delta_corners is not None else ""
        parts.append(f"Delta 15': +{delta_shots} tiri{c_txt}")
    if snapshot.xg_home is not None and snapshot.xg_away is not None:
        parts.append(f"xG {snapshot.xg_home:.2f}-{snapshot.xg_away:.2f}")
    cards_h = snapshot.home_yellow_cards + snapshot.home_red_cards
    cards_a = snapshot.away_yellow_cards + snapshot.away_red_cards
    if cards_h or cards_a:
        red_txt = ""
        if snapshot.home_red_cards or snapshot.away_red_cards:
            red_txt = f" (🟥 {snapshot.home_red_cards}-{snapshot.away_red_cards})"
        parts.append(f"Cartellini {cards_h}-{cards_a}{red_txt}")
    if snapshot.home_fouls or snapshot.away_fouls:
        parts.append(f"Falli {snapshot.home_fouls}-{snapshot.away_fouls}")
    return " | ".join(parts)


def _stake_for_prob(probability: float, cap: float = MAX_LIVE_STAKE_PCT) -> float:
    if probability >= 0.80:
        return min(cap, 0.030)
    if probability >= 0.72:
        return min(cap, 0.025)
    if probability >= 0.64:
        return min(cap, 0.020)
    return min(cap, 0.015)


def _radar_residual_state(snapshot: LiveMatchSnapshot, context: MatchContext | None) -> ResidualState:
    """Costruisce lo stato residuo stimando l'xG sui 90' con shrinkage se è noto solo l'xG live cumulato."""
    if snapshot.pre_match_xg_home is not None and snapshot.pre_match_xg_away is not None:
        xh, xa = snapshot.pre_match_xg_home, snapshot.pre_match_xg_away
    elif snapshot.xg_home is not None and snapshot.xg_away is not None and snapshot.minute >= 15:
        elapsed_frac = min(1.0, max(0.15, snapshot.minute / 90.0))
        prior_w = 0.45
        xh = min(3.2, max(0.55, (snapshot.xg_home + 1.35 * prior_w) / (elapsed_frac + prior_w)))
        xa = min(3.2, max(0.50, (snapshot.xg_away + 1.15 * prior_w) / (elapsed_frac + prior_w)))
    else:
        xh = snapshot.xg_home if snapshot.xg_home is not None else 1.35
        xa = snapshot.xg_away if snapshot.xg_away is not None else 1.15

    return project_residual(
        xh,
        xa,
        snapshot.minute,
        stoppage=snapshot.stoppage,
        home_goals=snapshot.home_goals,
        away_goals=snapshot.away_goals,
        home_reds=snapshot.home_red_cards,
        away_reds=snapshot.away_red_cards,
        home_shots=snapshot.home_shots,
        away_shots=snapshot.away_shots,
        home_shots_on_target=snapshot.home_shots_on_target,
        away_shots_on_target=snapshot.away_shots_on_target,
        recent_shots_home=snapshot.recent_shots_home,
        recent_shots_away=snapshot.recent_shots_away,
        home_corners=snapshot.home_corners,
        away_corners=snapshot.away_corners,
        corner_avg_home=snapshot.corner_avg_home,
        corner_avg_away=snapshot.corner_avg_away,
        favorite=snapshot.pre_match_favorite,
        context=context,
    )


def _state_from_snapshot(snapshot: LiveMatchSnapshot, context: MatchContext | None) -> ResidualState:
    return project_residual(
        snapshot.xg_home if snapshot.xg_home is not None else 1.3,
        snapshot.xg_away if snapshot.xg_away is not None else 1.1,
        snapshot.minute,
        stoppage=snapshot.stoppage,
        home_goals=snapshot.home_goals,
        away_goals=snapshot.away_goals,
        home_reds=snapshot.home_red_cards,
        away_reds=snapshot.away_red_cards,
        home_shots=snapshot.home_shots,
        away_shots=snapshot.away_shots,
        home_shots_on_target=snapshot.home_shots_on_target,
        away_shots_on_target=snapshot.away_shots_on_target,
        recent_shots_home=snapshot.recent_shots_home,
        recent_shots_away=snapshot.recent_shots_away,
        home_corners=snapshot.home_corners,
        away_corners=snapshot.away_corners,
        corner_avg_home=snapshot.corner_avg_home,
        corner_avg_away=snapshot.corner_avg_away,
        favorite=snapshot.pre_match_favorite,
        context=context,
    )


def _second_half_goals(snapshot: LiveMatchSnapshot) -> Optional[int]:
    if snapshot.ht_home_goals is not None and snapshot.ht_away_goals is not None:
        return (snapshot.home_goals - snapshot.ht_home_goals) + (snapshot.away_goals - snapshot.ht_away_goals)
    if snapshot.home_goals + snapshot.away_goals == 0 and snapshot.minute >= 46:
        return 0
    return None


def _signal(snapshot: LiveMatchSnapshot, item: PricedLiveMarket, ticket_info: str) -> LiveSnipeSignal:
    score = f"{snapshot.home_goals}-{snapshot.away_goals}"
    urgency = "🚨 ENTRA ORA (SUBITO)" if snapshot.minute >= 70 else "⚡ FINESTRA 3 MIN"
    return LiveSnipeSignal(
        fixture_id=snapshot.fixture_id,
        match_name=snapshot.match_name,
        trigger_type=item.family or "LIVE",
        minute=snapshot.minute,
        current_score=score,
        market_to_bet_now=item.market,
        exact_selection=item.market,
        ticket_context=ticket_info,
        urgency_level=urgency,
        real_probability_pct=item.probability * 100.0,
        target_odds_range=f"@ {item.book_odd:.2f}",
        tactical_rationale="; ".join(item.notes),
        netwin_category_path=_netwin_path(item.family),
        recommended_stake_pct=min(MAX_LIVE_STAKE_PCT, item.stake_pct),
        book_odd=item.book_odd,
        fair_odd=item.fair_odd,
        edge=item.edge,
    )


def _netwin_path(family: str) -> str:
    return {
        "CORNER": "Live > Angoli",
        "MULTIGOL": "Live > MultiGol",
        "COMBO": "Live > Combo",
        "NEXT_GOAL": "Live > Prossimo Gol",
        "OU": "Live > Totale Gol",
        "BTTS": "Live > Gol/NoGol",
    }.get(family, "Live")
