"""
services/live/telegram_radar_bot.py — Controllo remoto interattivo da Telegram per il Live Radar.

Gestisce via polling non bloccante (`getUpdates`, timeout=0) i comandi inviati dall'utente
dalla chat autorizzata (`TELEGRAM_CHAT_ID`):
  /status          — Stato attuale del radar (attivo/silenziato, scope, bankroll, Netwin, gare)
  /live            — Elenco partite live in scope con punteggio, tiri, delta 15', xG e warmup
  /stats           — Hit Rate reale dal diario (globale + per singolo trigger)
  /mute / /unmute  — Silenzia o riattiva gli alert automatici senza fermare il servizio
  /all / /perimeter— Commuta a caldo tra tutti i campionati e Perimetro Tier-1 BAgent
  /bankroll <eur>  — Aggiorna il bankroll in euro per lo stake live (max 3%)
  /help            — Mostra i comandi disponibili
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from html import escape as _html_escape
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import requests

from services.live.live_momentum_sniper import LiveMatchSnapshot
from services.live.radar_journal import RadarJournal

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OFFSET_PATH = ROOT / "data" / "radar_telegram_offset.json"


@dataclass
class RadarRuntimeState:
    """Stato condiviso in tempo reale tra loop radar, comandi Telegram e dashboard web."""

    muted: bool = False
    all_leagues: bool = False
    strict_odds: bool = False
    bankroll_eur: float = 200.0
    min_odd: float = 1.50
    max_odd: float = 2.30
    min_prob_pct: float = 70.0
    auto_book: bool = True
    live_double_enabled: bool = True
    cycle_count: int = 0
    last_scan_at: str = ""
    netwin_status: str = "non inizializzato"
    total_live_flashscore: int = 0
    live_in_scope: List[LiveMatchSnapshot] = field(default_factory=list)
    warmup_signals: List[Dict[str, Any]] = field(default_factory=list)
    recent_alerts: List[Dict[str, Any]] = field(default_factory=list)
    live_odds_book: Dict[str, Any] = field(default_factory=dict)
    upcoming_queue: List[Dict[str, Any]] = field(default_factory=list)
    total_upcoming_flashscore: int = 0


def compute_warmup_signals(snapshots: List[LiveMatchSnapshot]) -> List[Dict[str, Any]]:
    """
    Individua le partite 'in riscaldamento' (a 1 passo dal far scattare un trigger)
    per mostrarle su /live e nella dashboard web.
    """
    warmups: List[Dict[str, Any]] = []
    for s in snapshots:
        tot_shots = s.home_shots + s.away_shots
        tot_sot = s.home_shots_on_target + s.away_shots_on_target
        tot_cards = s.home_yellow_cards + s.away_yellow_cards + s.home_red_cards + s.away_red_cards
        tot_goals = s.home_goals + s.away_goals
        goal_diff = abs(s.home_goals - s.away_goals)
        live_xg = (s.xg_home or 0.0) + (s.xg_away or 0.0)
        d_shots = (s.recent_shots_home or 0) + (s.recent_shots_away or 0)

        if goal_diff >= 2 and s.minute >= 65:
            continue

        reasons: List[str] = []
        heat = 0

        if 30 <= s.minute <= 44 and tot_goals == 0 and tot_shots >= 8:
            reasons.append(f"0-0 caldo verso HT ({tot_shots} tiri, {tot_sot} SOT)")
            heat += 65
        if 58 <= s.minute <= 68 and goal_diff <= 1 and d_shots >= 3:
            reasons.append(f"Pressione in crescita (+{d_shots} tiri ultimi 15')")
            heat += 60
        if 45 <= s.minute <= 75 and goal_diff <= 1 and tot_cards == 3:
            reasons.append("3 cartellini: a 1 giallo dal trigger Tensione")
            heat += 55
        if 40 <= s.minute <= 75 and goal_diff <= 1 and (
            (s.home_goals == 0 and ((s.xg_home or 0.0) >= 1.15 or s.home_shots_on_target >= 4))
            or (s.away_goals == 0 and ((s.xg_away or 0.0) >= 1.15 or s.away_shots_on_target >= 4))
        ):
            reasons.append(f"Sotto-performance gol/xG (xG {live_xg:.2f})")
            heat += 70
        if 10 <= s.minute <= 78 and s.pre_match_favorite in ("HOME", "AWAY") and s.pre_match_odd_favorite <= 1.60 and tot_goals == 0 and s.minute >= 30:
            reasons.append("Favorita bloccata sullo 0-0")
            heat += 50

        if reasons:
            warmups.append(
                {
                    "fixture_id": s.fixture_id,
                    "match_name": s.match_name,
                    "league": s.league,
                    "minute": s.minute,
                    "score": f"{s.home_goals}-{s.away_goals}",
                    "heat": min(99, heat),
                    "reason": " • ".join(reasons),
                }
            )

    warmups.sort(key=lambda x: x["heat"], reverse=True)
    return warmups[:12]


class TelegramRadarCommander:
    """Gestore comandi Telegram non bloccante per il Live Radar."""

    def __init__(
        self,
        token: str,
        chat_id: str,
        offset_path: Path = DEFAULT_OFFSET_PATH,
        sender: Optional[Callable[[str], bool]] = None,
    ):
        self.token = (token or "").strip()
        self.chat_id = str(chat_id or "").strip()
        self.offset_path = Path(offset_path)
        self._sender = sender
        self._bot_id: str = self.token.split(":", 1)[0] if ":" in self.token else ""
        self._last_update_id: int = self._load_offset()

    def _load_offset(self) -> int:
        if not self.offset_path.exists():
            return 0
        try:
            data = json.loads(self.offset_path.read_text(encoding="utf-8"))
            saved_bot = str(data.get("bot_id") or "")
            if self._bot_id and saved_bot and saved_bot != self._bot_id:
                return 0
            return int(data.get("last_update_id", 0))
        except Exception:
            return 0

    def _save_offset(self) -> None:
        try:
            self.offset_path.parent.mkdir(parents=True, exist_ok=True)
            self.offset_path.write_text(
                json.dumps({"bot_id": self._bot_id, "last_update_id": self._last_update_id}),
                encoding="utf-8",
            )
        except Exception:
            pass

    def send(self, html_text: str) -> bool:
        if self._sender is not None:
            return self._sender(html_text)
        if not self.token or not self.chat_id:
            return False
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": html_text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=10,
            )
            return r.ok
        except Exception:
            return False

    _KNOWN_BARE_COMMANDS = {
        "status", "live", "stats", "mute", "unmute",
        "all", "perimeter", "bankroll", "help", "start",
    }

    def poll_and_handle(self, state: RadarRuntimeState, journal: RadarJournal) -> int:
        """Legge eventuali nuovi comandi Telegram (timeout=0) e risponde subito."""
        if not self.token or not self.chat_id:
            return 0
        try:
            r = requests.get(
                f"https://api.telegram.org/bot{self.token}/getUpdates",
                params={"offset": self._last_update_id + 1, "timeout": 0, "limit": 20},
                timeout=6,
            )
            if not r.ok:
                return 0
            updates = r.json().get("result") or []
        except Exception:
            return 0

        handled = 0
        for upd in updates:
            uid = int(upd.get("update_id") or 0)
            if uid > self._last_update_id:
                self._last_update_id = uid
            msg = upd.get("message") or {}
            chat = str((msg.get("chat") or {}).get("id") or "")
            text = str(msg.get("text") or "").strip()
            if not text or (self.chat_id and chat != self.chat_id):
                continue
            first_word = text.split()[0].lower().split("@")[0]
            if not text.startswith("/"):
                if first_word in self._KNOWN_BARE_COMMANDS:
                    text = "/" + text
                else:
                    continue
            reply = self.handle_command(text, state, journal)
            if reply:
                ok = self.send(reply)
                print(f"[TG] Comando '{text}' -> risposta {'OK' if ok else 'FALLITA'}")
                handled += 1

        if updates:
            self._save_offset()
        return handled

    def handle_command(self, text: str, state: RadarRuntimeState, journal: RadarJournal) -> str:
        """Interpreta ed esegue un comando Telegram, restituendo la risposta HTML."""
        parts = text.strip().split()
        cmd = parts[0].lower().split("@")[0]
        if not cmd.startswith("/"):
            cmd = "/" + cmd

        if cmd == "/status":
            scope = "TUTTI I CAMPIONATI" if state.all_leagues else "PERIMETRO BAGENT (Tier-1)"
            mode = "🔇 SILENZIATO" if state.muted else "🟢 ATTIVO"
            odds_mode = f"STRICT {state.min_odd:.2f}-{state.max_odd:.2f}" if state.strict_odds else f"Banda {state.min_odd:.2f}-{state.max_odd:.2f} (soft)"
            return (
                f"📡 <b>BAgent Live Radar — STATO</b>\n"
                f"• Stato alert: <b>{mode}</b>\n"
                f"• Scope: <b>{scope}</b>\n"
                f"• Bankroll live: <b>{state.bankroll_eur:.0f} €</b> (max 3% = {state.bankroll_eur * 0.03:.2f} €)\n"
                f"• Quote Netwin: <b>{_html_escape(state.netwin_status)}</b> ({odds_mode})\n"
                f"• Gare live: <b>{len(state.live_in_scope)}</b> in scope / {state.total_live_flashscore} totali\n"
                f"• Cicli completati: <b>{state.cycle_count}</b> (ultimo: {state.last_scan_at or '-'})"
            )

        if cmd == "/live":
            if not state.live_in_scope:
                return "⚽ Nessuna partita live in scope in questo momento."
            lines = [f"⚽ <b>PARTITE LIVE IN SCOPE ({len(state.live_in_scope)})</b>"]
            for s in state.live_in_scope[:12]:
                d_s = (s.recent_shots_home or 0) + (s.recent_shots_away or 0)
                delta_str = f" | Δ15': +{d_s} tiri" if (s.recent_shots_home is not None or s.recent_shots_away is not None) else ""
                xg_str = f" | xG {s.xg_home:.2f}-{s.xg_away:.2f}" if (s.xg_home is not None and s.xg_away is not None) else ""
                lines.append(
                    f"• <b>{s.minute}'</b> {_html_escape(s.match_name)} <b>{s.home_goals}-{s.away_goals}</b> "
                    f"(Tiri {s.home_shots}-{s.away_shots}, C {s.home_corners}-{s.away_corners}{delta_str}{xg_str})"
                )
            if state.warmup_signals:
                lines.append("\n🔥 <b>In avvicinamento al trigger:</b>")
                for w in state.warmup_signals[:4]:
                    lines.append(
                        f"• {w['minute']}' <b>{_html_escape(w['match_name'])}</b> ({w['score']}): {_html_escape(w['reason'])}"
                    )
            return "\n".join(lines)

        if cmd == "/stats":
            return journal.format_stats_telegram()

        if cmd == "/mute":
            state.muted = True
            return "🔇 <b>Alert automatici silenziati.</b> Il radar continua a registrare i dati. Usa /unmute per riattivarli."

        if cmd == "/unmute":
            state.muted = False
            return "🔔 <b>Alert automatici riattivati.</b>"

        if cmd == "/all":
            state.all_leagues = True
            return "🌍 Scope impostato su <b>TUTTI I CAMPIONATI</b> (include EFL e leghe secondarie)."

        if cmd == "/perimeter":
            state.all_leagues = False
            return "🎯 Scope impostato su <b>PERIMETRO BAGENT (Tier-1 TV/VAR)</b>."

        if cmd == "/bankroll":
            if len(parts) < 2:
                return f"💰 Bankroll attuale: <b>{state.bankroll_eur:.0f} €</b>. Uso: <code>/bankroll 500</code>"
            try:
                val = float(parts[1].replace(",", "."))
                if val <= 0:
                    raise ValueError
                state.bankroll_eur = val
                return f"💰 Bankroll aggiornato a <b>{val:.0f} €</b> (stake live max 3% = <b>{val * 0.03:.2f} €</b>)."
            except ValueError:
                return "⚠ Valore non valido. Esempio: <code>/bankroll 400</code>"

        if cmd in ("/help", "/start"):
            return (
                "🤖 <b>Comandi BAgent Live Radar</b>\n"
                "• <code>/status</code> — Stato sistema, scope, bankroll e Netwin\n"
                "• <code>/live</code> — Partite live monitorate + delta 15' + warmup\n"
                "• <code>/stats</code> — Hit Rate reale del diario per trigger\n"
                "• <code>/mute</code> / <code>/unmute</code> — Silenzia o riattiva gli alert\n"
                "• <code>/all</code> / <code>/perimeter</code> — Tutti i campionati vs Perimetro Tier-1\n"
                "• <code>/bankroll 500</code> — Aggiorna bankroll stake live (max 3%)"
            )

        return "Comando non riconosciuto. Usa <code>/help</code> per la lista comandi."
