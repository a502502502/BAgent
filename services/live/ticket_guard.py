"""
services/live/ticket_guard.py — Modulo difensivo sui ticket attivi dell'utente.

Integra LiveHedgeInsuranceEngine nel Live Radar per due segnali chiave:
1. HEDGE_LAST_SELECTION: quando in un ticket attivo manca solo 1 selezione ancora
   live al 68'-88' in vantaggio o in bilico, calcola gli stake esatti di copertura
   (Recupero Capitale break-even e Profitto Bilanciato).
2. DEAD_MATCH_STOP: quando una selezione su gol (Over / Gol / MultiGol) arriva al
   58'-72' ancora lontana dal target con < 5 tiri totali e xG combinato < 0.45,
   avvisa di NON inseguire live.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from services.betting.live_hedge_insurance_engine import LiveHedgeInsuranceEngine
from services.live.live_momentum_sniper import LiveMatchSnapshot, LiveRadarAlert

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_TICKETS_PATH = ROOT / "data" / "active_user_tickets.json"


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def load_active_tickets(path: Path = DEFAULT_TICKETS_PATH) -> List[Dict[str, Any]]:
    """Carica i soli ticket aperti (OPEN / PENDING / LIVE / IN_PLAY)."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        tickets = raw if isinstance(raw, list) else raw.get("tickets", [])
        active: List[Dict[str, Any]] = []
        for t in tickets:
            if not isinstance(t, dict):
                continue
            status = str(t.get("status") or "OPEN").upper()
            if status in ("WON", "LOST", "VOID", "SETTLED", "CHIUSO", "CLOSED"):
                continue
            active.append(t)
        return active
    except Exception:
        return []


def _matches_team_pair(sel_match: str, home_team: str, away_team: str) -> bool:
    sm = _norm(sel_match)
    if not sm:
        return False
    h_toks = [t for t in _norm(home_team).split() if len(t) >= 4]
    a_toks = [t for t in _norm(away_team).split() if len(t) >= 4]
    if not h_toks or not a_toks:
        return _norm(home_team) in sm and _norm(away_team) in sm
    return any(t in sm for t in h_toks) and any(t in sm for t in a_toks)


def _is_goal_chasing_market(market: str) -> Tuple[bool, float]:
    """Ritorna (True, soglia_gol) se la selezione richiede gol ancora da segnare."""
    low = (market or "").lower()
    if "corner" in low or "cartellin" in low or "under" in low:
        return False, 0.0
    m = re.search(r"over\s+(\d+(?:\.\d+)?)", low)
    if m:
        return True, float(m.group(1))
    if "gol" in low and "nogol" not in low and "no gol" not in low:
        if "multigol" in low:
            mg = re.search(r"(\d+)\s*-\s*(\d+)", low)
            return (True, float(int(mg.group(1)) - 0.5)) if mg else (False, 0.0)
        return True, 1.5
    return False, 0.0


def _opposite_hedge_hint(market: str, snapshot: LiveMatchSnapshot) -> Tuple[Optional[str], float]:
    """Suggerisce il mercato opposto per la copertura live e una quota indicativa di riferimento."""
    low = (market or "").lower()
    total_goals = snapshot.home_goals + snapshot.away_goals
    if "under" in low:
        m = re.search(r"under\s+(\d+(?:\.\d+)?)", low)
        if m:
            line = float(m.group(1))
            if total_goals < line and (line - total_goals) <= 1.0:
                return f"Over {line:.1f} Gol Live (copertura)", 2.60
    if "over" in low:
        m = re.search(r"over\s+(\d+(?:\.\d+)?)", low)
        if m:
            line = float(m.group(1))
            if total_goals < line and (line - total_goals) <= 1.0:
                return f"Under {line:.1f} Gol Live (copertura)", 1.90
    if low.startswith("1x") and snapshot.home_goals >= snapshot.away_goals and (snapshot.home_goals - snapshot.away_goals) <= 1:
        return f"2 Live ({snapshot.away_team}) o X2 copertura", 4.50 if snapshot.home_goals > snapshot.away_goals else 2.80
    if low.startswith("x2") and snapshot.away_goals >= snapshot.home_goals and (snapshot.away_goals - snapshot.home_goals) <= 1:
        return f"1 Live ({snapshot.home_team}) o 1X copertura", 4.50 if snapshot.away_goals > snapshot.home_goals else 2.80
    return None, 0.0


class TicketLiveGuard:
    """Controlla i ticket attivi dell'utente durante il live per Hedge e Partita Morta."""

    def __init__(self, hedge_engine: Optional[LiveHedgeInsuranceEngine] = None):
        self.hedge_engine = hedge_engine or LiveHedgeInsuranceEngine()

    def evaluate_snapshot(
        self,
        snapshot: LiveMatchSnapshot,
        active_tickets: List[Dict[str, Any]],
        live_book_odds: Optional[Dict[str, float]] = None,
    ) -> List[LiveRadarAlert]:
        if not active_tickets or snapshot.minute <= 0:
            return []

        alerts: List[LiveRadarAlert] = []
        total_goals = snapshot.home_goals + snapshot.away_goals
        total_shots = snapshot.home_shots + snapshot.away_shots
        live_xg = (snapshot.xg_home or 0.0) + (snapshot.xg_away or 0.0)
        score_str = f"{snapshot.home_goals}-{snapshot.away_goals}"

        for ticket in active_tickets:
            sels = ticket.get("selections") or ticket.get("legs") or []
            if not sels:
                continue
            ticket_id = str(ticket.get("id") or ticket.get("ticket_id") or ticket.get("name") or "Ticket")
            stake_eur = float(ticket.get("stake_eur") or ticket.get("stake") or 10.0)
            total_odd = float(ticket.get("total_odd") or ticket.get("total_odds") or 2.0)
            potential_payout = float(ticket.get("potential_payout") or round(stake_eur * total_odd, 2))

            matched_sel: Optional[Dict[str, Any]] = None
            pending_others = 0
            lost_any = False

            for sel in sels:
                sel_match = str(sel.get("match") or sel.get("match_name") or "")
                sel_status = str(sel.get("status") or "PENDING").upper()
                if sel_status == "LOST":
                    lost_any = True
                if _matches_team_pair(sel_match, snapshot.home_team, snapshot.away_team):
                    matched_sel = sel
                elif sel_status not in ("WON", "WIN", "VINTA"):
                    pending_others += 1

            if matched_sel is None or lost_any:
                continue

            market_label = str(matched_sel.get("market") or matched_sel.get("selection") or "")

            # 1. ALERT COPERTURA / HEDGE ("Manca solo questa selezione", 68'–88')
            if pending_others == 0 and 68 <= snapshot.minute <= 88:
                hedge_mkt, est_odd = _opposite_hedge_hint(market_label, snapshot)
                if hedge_mkt and potential_payout > stake_eur * 1.4:
                    # Usa quota live reale se presente nel book
                    real_odd = _lookup_opposite_odd(hedge_mkt, live_book_odds)
                    used_odd = real_odd or est_odd
                    be = self.hedge_engine.calculate_hedge_stake(stake_eur, potential_payout, used_odd, mode="break_even")
                    bal = self.hedge_engine.calculate_hedge_stake(stake_eur, potential_payout, used_odd, mode="balanced_profit")
                    odd_src = f"quota live @{used_odd:.2f}" if real_odd else f"quota stimata @{used_odd:.2f} (verificare su Netwin)"
                    alerts.append(
                        LiveRadarAlert(
                            fixture_id=snapshot.fixture_id,
                            match_name=snapshot.match_name,
                            league=snapshot.league,
                            minute=snapshot.minute,
                            current_score=score_str,
                            trigger_code="HEDGE_LAST_SELECTION",
                            title=f"COPERTURA / HEDGE — ULTIMA SELEZIONE ({ticket_id})",
                            urgency="🛡️ VALUTA COPERTURA",
                            recommended_markets=[
                                f"{hedge_mkt} — Break-Even: {be.get('hedge_stake', 0):.2f} €",
                                f"{hedge_mkt} — Profitto Bilanciato: {bal.get('hedge_stake', 0):.2f} € (netto +{bal.get('net_profit_both_ways', 0):.2f} €)",
                            ],
                            estimated_probability_pct=100.0,
                            recommended_stake_pct=0.03,
                            metrics_summary=(
                                f"Ticket {ticket_id} | Stake {stake_eur:.2f} € -> Vincita pot. {potential_payout:.2f} € | "
                                f"Tiri {snapshot.home_shots}-{snapshot.away_shots}"
                            ),
                            rationale=(
                                f"Tutte le altre selezioni del ticket sono già chiuse; resta solo '{market_label}' al {snapshot.minute}'. "
                                f"Calcolo copertura su {odd_src}."
                            ),
                            state_key=f"{ticket_id}:{score_str}",
                            ticket_context=f"{ticket_id}: {market_label}",
                        )
                    )

            # 2. ALERT "PARTITA MORTA" (58'–72', selezione su gol ferma con volume bassissimo)
            is_goal_mkt, needed_line = _is_goal_chasing_market(market_label)
            if (
                is_goal_mkt
                and 58 <= snapshot.minute <= 72
                and total_goals < needed_line
                and total_shots <= 5
                and (snapshot.xg_home is None or live_xg < 0.45)
            ):
                alerts.append(
                    LiveRadarAlert(
                        fixture_id=snapshot.fixture_id,
                        match_name=snapshot.match_name,
                        league=snapshot.league,
                        minute=snapshot.minute,
                        current_score=score_str,
                        trigger_code="DEAD_MATCH_STOP",
                        title=f"STOP — PARTITA MORTA ({ticket_id})",
                        urgency="🛑 NON INSEGUIRE LIVE",
                        recommended_markets=[
                            "NESSUNA GIOCATA LIVE (evita raddoppi o recuperi)",
                        ],
                        estimated_probability_pct=15.0,
                        recommended_stake_pct=0.0,
                        metrics_summary=(
                            f"Tiri totali {total_shots} (SOT {snapshot.home_shots_on_target + snapshot.away_shots_on_target}) | "
                            + (f"xG {live_xg:.2f} | " if snapshot.xg_home is not None else "")
                            + f"Selezione in ticket: {market_label}"
                        ),
                        rationale=(
                            f"Al {snapshot.minute}' la partita ha ritmo bloccato (<= 5 tiri totali e xG bassissimo): "
                            f"non inseguire '{market_label}' in live."
                        ),
                        state_key=ticket_id,
                        ticket_context=f"{ticket_id}: {market_label}",
                    )
                )

        return alerts


def _lookup_opposite_odd(hedge_mkt: str, live_book_odds: Optional[Dict[str, float]]) -> Optional[float]:
    if not live_book_odds:
        return None
    low = hedge_mkt.lower()
    for k, v in live_book_odds.items():
        if v and v > 1.05 and k.lower() in low:
            return float(v)
    return None
