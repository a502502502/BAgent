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
    """Gestore comandi e menu interattivo Telegram (non bloccante) per il Live Radar."""

    BOT_COMMANDS: List[Dict[str, str]] = [
        {"command": "menu", "description": "Apri pannello pulsanti rapidi"},
        {"command": "status", "description": "Stato Radar, filtri e Netwin"},
        {"command": "live", "description": "Partite live monitorate e warmup"},
        {"command": "giocatori", "description": "Marcatori, ammoniti in campo, cambi e arbitro live"},
        {"command": "coda", "description": "Prossime partite in coda (Oggi e Domani)"},
        {"command": "stats", "description": "Hit Rate reale, P&L € e ROI %"},
        {"command": "mute", "description": "Silenzia alert automatici"},
        {"command": "unmute", "description": "Riattiva alert automatici"},
        {"command": "perimeter", "description": "Solo Perimetro Tier-1 BAgent"},
        {"command": "all", "description": "Tutti i campionati"},
        {"command": "autobook", "description": "Attiva/Disattiva Auto-Book Netwin"},
        {"command": "doppia", "description": "Attiva/Disattiva Doppia Live 5m"},
        {"command": "help", "description": "Guida comandi"},
    ]

    _KNOWN_BARE_COMMANDS = {
        "menu", "status", "live", "giocatori", "coda", "stats", "mute", "unmute",
        "all", "perimeter", "autobook", "doppia", "bankroll", "help", "start",
    }

    _KEYBOARD_BUTTON_MAP: Dict[str, str] = {
        "📊 stato": "/status",
        "stato": "/status",
        "⚽ live": "/live",
        "👤 giocatori": "/giocatori",
        "giocatori": "/giocatori",
        "🕒 coda": "/coda",
        "coda": "/coda",
        "📈 stats": "/stats",
        "⚙️ controlli": "/menu",
        "controlli": "/menu",
        "🎛️ menu": "/menu",
    }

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

    @staticmethod
    def build_reply_keyboard() -> Dict[str, Any]:
        """Tastiera rapida persistente in basso nella chat Telegram (zero digitazione)."""
        return {
            "keyboard": [
                [{"text": "📊 Stato"}, {"text": "⚽ Live"}, {"text": "👤 Giocatori"}],
                [{"text": "🕒 Coda"}, {"text": "📈 Stats"}, {"text": "⚙️ Controlli"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    @staticmethod
    def build_inline_menu(state: RadarRuntimeState) -> Dict[str, Any]:
        """Pulsantiera inline interattiva con stato in tempo reale dei toggle principali."""
        mute_lbl = "🔇 Silenziato (Attiva)" if state.muted else "🔔 Alert ON (Muta)"
        scope_lbl = "🌍 Tutte (→ Tier-1)" if state.all_leagues else "🎯 Tier-1 (→ Tutte)"
        book_lbl = "🎟️ Auto-Book: ON" if state.auto_book else "🎟️ Auto-Book: OFF"
        dbl_lbl = "⚡ Doppia 5m: ON" if state.live_double_enabled else "⚡ Doppia 5m: OFF"
        return {
            "inline_keyboard": [
                [
                    {"text": "📊 Stato", "callback_data": "cb:status"},
                    {"text": "⚽ Live", "callback_data": "cb:live"},
                    {"text": "👤 Giocatori", "callback_data": "cb:giocatori"},
                    {"text": "🕒 Coda", "callback_data": "cb:coda"},
                ],
                [
                    {"text": mute_lbl, "callback_data": "cb:toggle_mute"},
                    {"text": scope_lbl, "callback_data": "cb:toggle_scope"},
                ],
                [
                    {"text": book_lbl, "callback_data": "cb:toggle_autobook"},
                    {"text": dbl_lbl, "callback_data": "cb:toggle_double"},
                ],
                [
                    {"text": "📈 Stats & P&L", "callback_data": "cb:stats"},
                    {"text": "🔄 Aggiorna Menu", "callback_data": "cb:menu"},
                ],
            ]
        }

    def register_bot_commands(self) -> bool:
        """Registra i comandi nel pulsante nativo 'Menu' (/) in basso a sinistra su Telegram."""
        if not self.token:
            return False
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{self.token}/setMyCommands",
                json={"commands": self.BOT_COMMANDS},
                timeout=8,
            )
            return r.ok
        except Exception:
            return False

    def send(self, html_text: str, reply_markup: Optional[Dict[str, Any]] = None) -> bool:
        if self._sender is not None:
            return self._sender(html_text)
        if not self.token or not self.chat_id:
            return False
        payload: Dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": html_text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json=payload,
                timeout=10,
            )
            return r.ok
        except Exception:
            return False

    def _edit_message(
        self,
        message_id: int,
        html_text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> bool:
        if not self.token or not self.chat_id or not message_id:
            return False
        payload: Dict[str, Any] = {
            "chat_id": self.chat_id,
            "message_id": int(message_id),
            "text": html_text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{self.token}/editMessageText",
                json=payload,
                timeout=8,
            )
            return r.ok
        except Exception:
            return False

    def _answer_callback(self, callback_id: str, toast: str = "") -> None:
        if not self.token or not callback_id:
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.token}/answerCallbackQuery",
                json={"callback_query_id": callback_id, "text": toast[:180]},
                timeout=6,
            )
        except Exception:
            pass

    def handle_callback_data(
        self,
        data: str,
        state: RadarRuntimeState,
        journal: RadarJournal,
    ) -> tuple[str, str, bool]:
        """Gestisce un tap su un pulsante inline.

        Ritorna `(html_reply, toast_text, edit_in_place)`.
        """
        action = (data or "").strip().lower()
        if action == "cb:toggle_mute":
            state.muted = not state.muted
            toast = "🔇 Alert silenziati" if state.muted else "🔔 Alert riattivati"
            return self.format_menu_panel(state), toast, True
        if action == "cb:toggle_scope":
            state.all_leagues = not state.all_leagues
            toast = "🌍 Tutte le Leghe" if state.all_leagues else "🎯 Perimetro Tier-1"
            return self.format_menu_panel(state), toast, True
        if action == "cb:toggle_autobook":
            state.auto_book = not state.auto_book
            toast = "🎟️ Auto-Book ON" if state.auto_book else "🎟️ Auto-Book OFF"
            return self.format_menu_panel(state), toast, True
        if action == "cb:toggle_double":
            state.live_double_enabled = not state.live_double_enabled
            toast = "⚡ Doppia 5m ON" if state.live_double_enabled else "⚡ Doppia 5m OFF"
            return self.format_menu_panel(state), toast, True
        if action == "cb:menu":
            return self.format_menu_panel(state), "🔄 Menu aggiornato", True
        if action == "cb:status":
            return self.handle_command("/status", state, journal), "📊 Stato aggiornato", True
        if action == "cb:live":
            return self.handle_command("/live", state, journal), "⚽ Live aggiornato", True
        if action == "cb:giocatori":
            return self.handle_command("/giocatori", state, journal), "👤 Eventi giocatori aggiornati", True
        if action == "cb:coda":
            return self.handle_command("/coda", state, journal), "🕒 Coda aggiornata", True
        if action == "cb:stats":
            return self.handle_command("/stats", state, journal), "📈 Statistiche aggiornate", True
        return self.format_menu_panel(state), "OK", True

    def format_menu_panel(self, state: RadarRuntimeState) -> str:
        scope = "🌍 Tutte le Leghe" if state.all_leagues else "🎯 Perimetro Tier-1"
        mode = "🔇 SILENZIATO" if state.muted else "🟢 ATTIVO"
        return (
            f"🎛️ <b>BAgent Live Radar — MENU RAPIDO</b>\n"
            f"• Stato: <b>{mode}</b> | Scope: <b>{scope}</b>\n"
            f"• Quota: <b>{state.min_odd:.2f}–{state.max_odd:.2f}</b> | Prob ≥ <b>{state.min_prob_pct:.0f}%</b>\n"
            f"• Auto-Book: <b>{'ON' if state.auto_book else 'OFF'}</b> | Doppia 5m: <b>{'ON' if state.live_double_enabled else 'OFF'}</b>\n"
            f"• Bankroll: <b>{state.bankroll_eur:.0f} €</b> (max 3% = {state.bankroll_eur * 0.03:.2f} €)\n"
            f"• Live in scope: <b>{len(state.live_in_scope)}</b> | In coda: <b>{state.total_upcoming_flashscore}</b>\n\n"
            f"<i>Tocca un pulsante qui sotto per controllare il Radar:</i>"
        )

    def poll_and_handle(self, state: RadarRuntimeState, journal: RadarJournal) -> int:
        """Legge nuovi comandi e tap sui pulsanti inline (timeout=0) e risponde subito."""
        if not self.token or not self.chat_id:
            return 0
        try:
            r = requests.get(
                f"https://api.telegram.org/bot{self.token}/getUpdates",
                params={
                    "offset": self._last_update_id + 1,
                    "timeout": 0,
                    "limit": 20,
                    "allowed_updates": json.dumps(["message", "callback_query"]),
                },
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

            # 1. Tap su pulsante inline (callback_query)
            cb = upd.get("callback_query")
            if isinstance(cb, dict):
                cb_msg = cb.get("message") or {}
                cb_chat = str((cb_msg.get("chat") or {}).get("id") or "")
                cb_id = str(cb.get("id") or "")
                cb_data = str(cb.get("data") or "")
                if self.chat_id and cb_chat != self.chat_id:
                    continue
                reply, toast, edit_in_place = self.handle_callback_data(cb_data, state, journal)
                self._answer_callback(cb_id, toast)
                markup = self.build_inline_menu(state)
                msg_id = int(cb_msg.get("message_id") or 0)
                ok = False
                if edit_in_place and msg_id:
                    ok = self._edit_message(msg_id, reply, reply_markup=markup)
                if not ok:
                    ok = self.send(reply, reply_markup=markup)
                print(f"[TG] Callback '{cb_data}' -> {'OK' if ok else 'FALLITA'}")
                handled += 1
                continue

            # 2. Messaggio di testo (slash, bare command o tasto tastiera rapida)
            msg = upd.get("message") or {}
            chat = str((msg.get("chat") or {}).get("id") or "")
            text = str(msg.get("text") or "").strip()
            if not text or (self.chat_id and chat != self.chat_id):
                continue

            mapped = self._KEYBOARD_BUTTON_MAP.get(text.lower())
            if mapped:
                text = mapped
            elif not text.startswith("/"):
                first_word = text.split()[0].lower().split("@")[0]
                if first_word in self._KNOWN_BARE_COMMANDS:
                    text = "/" + text
                else:
                    continue

            cmd_key = text.split()[0].lower().split("@")[0]
            reply = self.handle_command(text, state, journal)
            if reply:
                if cmd_key in ("/start", "/menu"):
                    # Attiva la tastiera fissa in basso e poi invia il pannello inline
                    self.send("⌨️ Tastiera rapida attivata in basso.", reply_markup=self.build_reply_keyboard())
                    ok = self.send(reply, reply_markup=self.build_inline_menu(state))
                elif cmd_key in ("/status", "/live", "/giocatori", "/coda", "/stats", "/mute", "/unmute", "/all", "/perimeter", "/autobook", "/doppia"):
                    ok = self.send(reply, reply_markup=self.build_inline_menu(state))
                else:
                    ok = self.send(reply, reply_markup=self.build_reply_keyboard())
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

        if cmd in ("/menu", "/start"):
            return self.format_menu_panel(state)

        if cmd == "/status":
            scope = "TUTTI I CAMPIONATI" if state.all_leagues else "PERIMETRO BAGENT (Tier-1)"
            mode = "🔇 SILENZIATO" if state.muted else "🟢 ATTIVO"
            odds_mode = f"STRICT {state.min_odd:.2f}-{state.max_odd:.2f}" if state.strict_odds else f"Banda {state.min_odd:.2f}-{state.max_odd:.2f} (soft)"
            return (
                f"📡 <b>BAgent Live Radar — STATO</b>\n"
                f"• Stato alert: <b>{mode}</b>\n"
                f"• Scope: <b>{scope}</b>\n"
                f"• Filtri: <b>Prob ≥ {state.min_prob_pct:.0f}%</b> | Auto-Book <b>{'ON' if state.auto_book else 'OFF'}</b> | Doppia 5m <b>{'ON' if state.live_double_enabled else 'OFF'}</b>\n"
                f"• Bankroll live: <b>{state.bankroll_eur:.0f} €</b> (max 3% = {state.bankroll_eur * 0.03:.2f} €)\n"
                f"• Quote Netwin: <b>{_html_escape(state.netwin_status)}</b> ({odds_mode})\n"
                f"• Gare live: <b>{len(state.live_in_scope)}</b> in scope / {state.total_live_flashscore} totali | In coda: <b>{state.total_upcoming_flashscore}</b>\n"
                f"• Cicli completati: <b>{state.cycle_count}</b> (ultimo: {state.last_scan_at or '-'})"
            )

        if cmd == "/live":
            if not state.live_in_scope:
                return "⚽ Nessuna partita live in scope in questo momento.\nUsa <b>🕒 Coda</b> per vedere le prossime in programma."
            lines = [f"⚽ <b>PARTITE LIVE IN SCOPE ({len(state.live_in_scope)})</b>"]
            for s in state.live_in_scope[:12]:
                d_s = (s.recent_shots_home or 0) + (s.recent_shots_away or 0)
                delta_str = f" | Δ15': +{d_s} tiri" if (s.recent_shots_home is not None or s.recent_shots_away is not None) else ""
                xg_str = f" | xG {s.xg_home:.2f}-{s.xg_away:.2f}" if (s.xg_home is not None and s.xg_away is not None) else ""
                booked = (s.incidents or {}).get("booked_on_pitch") or []
                booked_str = f" | 🟨 {len(booked)} in campo" if booked else ""
                lines.append(
                    f"• <b>{s.minute}'</b> {_html_escape(s.match_name)} <b>{s.home_goals}-{s.away_goals}</b> "
                    f"(Tiri {s.home_shots}-{s.away_shots}, C {s.home_corners}-{s.away_corners}{delta_str}{xg_str}{booked_str})"
                )
            if state.warmup_signals:
                lines.append("\n🔥 <b>In avvicinamento al trigger:</b>")
                for w in state.warmup_signals[:4]:
                    lines.append(
                        f"• {w['minute']}' <b>{_html_escape(w['match_name'])}</b> ({w['score']}): {_html_escape(w['reason'])}"
                    )
            return "\n".join(lines)

        if cmd == "/giocatori":
            if not state.live_in_scope:
                return "👤 Nessuna partita live in scope in questo momento."
            lines = ["👤 <b>EVENTI GIOCATORI LIVE (Flashscore df_sui_1_)</b>"]
            any_events = False
            for s in state.live_in_scope[:10]:
                inc = s.incidents or {}
                ref = inc.get("referee") or ""
                scorers = inc.get("scorers") or []
                booked = inc.get("booked_on_pitch") or []
                reds = inc.get("red_cards") or []
                injuries = inc.get("injuries") or []
                if not (ref or scorers or booked or reds or injuries):
                    continue
                any_events = True
                ref_part = f" · 🧑‍⚖️ {_html_escape(ref)}" if ref else ""
                lines.append(f"\n<b>{s.minute}' {_html_escape(s.match_name)} ({s.home_goals}-{s.away_goals})</b>{ref_part}")
                if scorers:
                    s_txt = ", ".join(
                        f"{x['minute']} {_html_escape(x['player'])}" + (f" ({_html_escape(x['assist'])})" if x.get("assist") else "")
                        for x in scorers
                    )
                    lines.append(f"  ⚽ Gol: {s_txt}")
                if booked:
                    b_txt = ", ".join(f"{x['minute']} {_html_escape(x['player'])}" for x in booked)
                    lines.append(f"  🟨 Ammoniti in campo: {b_txt}")
                if reds:
                    r_txt = ", ".join(f"{x['minute']} {_html_escape(x['player'])}" for x in reds)
                    lines.append(f"  🟥 Espulsi: {r_txt}")
                if injuries:
                    i_txt = ", ".join(f"{x['minute']} {_html_escape(x['out'])} → {_html_escape(x['in'])}" for x in injuries)
                    lines.append(f"  🚑 Infortuni: {i_txt}")
            if not any_events:
                return "👤 Nessun evento individuale (gol/ammoniti/cambi) registrato finora sulle partite live in scope."
            return "\n".join(lines)

        if cmd == "/coda":
            import time as _time
            now_ts = int(_time.time())
            items = [
                u for u in (state.upcoming_queue or [])
                if (state.all_leagues or u.get("in_perimeter"))
                and (int(u.get("kickoff_ts") or 0) == 0 or int(u.get("kickoff_ts") or 0) >= now_ts - 300)
            ]
            if not items:
                extra_hint = (
                    f"\n<i>({state.total_upcoming_flashscore} gare disponibili fuori perimetro: premi 🌍 Tutte per vederle)</i>"
                    if (not state.all_leagues and state.total_upcoming_flashscore > 0)
                    else ""
                )
                return f"🕒 Nessuna partita in coda in scope (Oggi, Domani &amp; Dopodomani).{extra_hint}"
            scope_lbl = "Tutte le Leghe" if state.all_leagues else "Campionati Principali (Tier-1)"
            lines = [f"🕒 <b>PARTITE IN CODA (3 GIORNI) — {scope_lbl} ({len(items)})</b>"]
            for u in items[:25]:
                ko_ts = int(u.get("kickoff_ts") or 0)
                mins = max(0, (ko_ts - now_ts) // 60) if ko_ts > 0 else int(u.get("minutes_to_kickoff") or 0)
                cd = f"tra {mins}m" if mins < 60 else f"tra {mins // 60}h {mins % 60}m"
                lines.append(
                    f"• <b>{_html_escape(str(u.get('kickoff_time') or ''))}</b> ({cd}) — "
                    f"<b>{_html_escape(str(u.get('match_name') or ''))}</b> "
                    f"<i>({_html_escape(str(u.get('league') or ''))})</i>"
                )
            return "\n".join(lines)

        if cmd == "/stats":
            return journal.format_stats_telegram(bankroll_eur=state.bankroll_eur)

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

        if cmd == "/autobook":
            state.auto_book = not state.auto_book
            return f"🎟️ Auto-Prenotazione Netwin impostata su <b>{'ON' if state.auto_book else 'OFF'}</b>."

        if cmd == "/doppia":
            state.live_double_enabled = not state.live_double_enabled
            return f"⚡ Doppia Live (finestra 5m) impostata su <b>{'ON' if state.live_double_enabled else 'OFF'}</b>."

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

        if cmd == "/help":
            return (
                "🤖 <b>Comandi BAgent Live Radar</b>\n"
                "• <code>/menu</code> — Apri pannello pulsanti rapidi + tastiera fissa\n"
                "• <code>/status</code> — Stato sistema, filtri, bankroll e Netwin\n"
                "• <code>/live</code> — Partite live monitorate + delta 15' + warmup\n"
                "• <code>/coda</code> — Prossime partite in coda (Oggi e Domani)\n"
                "• <code>/stats</code> — Hit Rate reale, P&amp;L € e ROI %\n"
                "• <code>/mute</code> / <code>/unmute</code> — Silenzia o riattiva gli alert\n"
                "• <code>/all</code> / <code>/perimeter</code> — Tutti i campionati vs Perimetro Tier-1\n"
                "• <code>/autobook</code> / <code>/doppia</code> — Toggle Auto-Book e Doppia Live\n"
                "• <code>/bankroll 500</code> — Aggiorna bankroll stake live (max 3%)"
            )

        return "Comando non riconosciuto. Usa <code>/menu</code> o <code>/help</code>."
