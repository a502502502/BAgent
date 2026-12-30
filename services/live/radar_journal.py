"""
services/live/radar_journal.py — Diario persistente degli alert live e verifica esiti FT.

Salva ogni alert emesso dal Live Radar in `data/live_radar_history.json` (e opzionalmente
nella tabella `live_radar_alerts` di `data/bagent.db`), controlla automaticamente a fine
partita (status FT da Flashscore) se il mercato primario suggerito è entrato (WON/LOST/VOID)
e calcola l'Hit Rate reale complessivo e per singolo trigger.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from services.live.live_momentum_sniper import LiveRadarAlert

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_JOURNAL_PATH = ROOT / "data" / "live_radar_history.json"
DEFAULT_DB_PATH = ROOT / "data" / "bagent.db"


def evaluate_market_outcome(
    market: str,
    home_team: str,
    away_team: str,
    home_goals: int,
    away_goals: int,
    ht_home_goals: Optional[int] = None,
    ht_away_goals: Optional[int] = None,
    home_corners: Optional[int] = None,
    away_corners: Optional[int] = None,
    home_cards: Optional[int] = None,
    away_cards: Optional[int] = None,
) -> Optional[str]:
    """
    Valuta se un mercato asimmetrico consigliato dal radar è WON, LOST o None (non verificabile).
    """
    if not market:
        return None
    # Rimuove eventuali suffissi informativi tra parentesi quadre o quote "@ 1.65"
    clean = re.sub(r"\[.*?\]", "", market)
    clean = re.sub(r"@\s*\d+(?:[.,]\d+)?", "", clean).strip()
    low = clean.lower()
    total_goals = home_goals + away_goals

    def _team_in_label(text_low: str, team_name: str) -> bool:
        t = (team_name or "").strip().lower()
        if not t or "totali" in text_low:
            return False
        return re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text_low) is not None

    # 1. Corner (squadra o totali)
    if "corner" in low or "angoli" in low:
        m = re.search(r"(over|under)\s+(\d+(?:\.\d+)?)", low)
        if not m or home_corners is None or away_corners is None:
            return None
        side, line = m.group(1), float(m.group(2))
        if _team_in_label(low, home_team):
            val = home_corners
        elif _team_in_label(low, away_team):
            val = away_corners
        else:
            val = home_corners + away_corners
        return "WON" if ((val > line) if side == "over" else (val < line)) else "LOST"

    # 2. Cartellini
    if "cartellin" in low or "card" in low:
        m = re.search(r"(over|under)\s+(\d+(?:\.\d+)?)", low)
        if not m or home_cards is None or away_cards is None:
            return None
        side, line = m.group(1), float(m.group(2))
        if _team_in_label(low, home_team):
            val = home_cards
        elif _team_in_label(low, away_team):
            val = away_cards
        else:
            val = home_cards + away_cards
        return "WON" if ((val > line) if side == "over" else (val < line)) else "LOST"

    # 3. Doppia Chance (1X / X2 / 12)
    if low.startswith("1x"):
        return "WON" if home_goals >= away_goals else "LOST"
    if low.startswith("x2"):
        return "WON" if away_goals >= home_goals else "LOST"
    if low.startswith("12"):
        return "WON" if home_goals != away_goals else "LOST"

    # 4. MultiGol 2° Tempo
    if "multigol" in low and ("2°" in low or "2º" in low or "secondo tempo" in low):
        m = re.search(r"(\d+)\s*-\s*(\d+)", low)
        if not m or ht_home_goals is None or ht_away_goals is None:
            return None
        lo, hi = int(m.group(1)), int(m.group(2))
        sh_goals = max(0, (home_goals - ht_home_goals) + (away_goals - ht_away_goals))
        return "WON" if lo <= sh_goals <= hi else "LOST"

    # 5. MultiGol partita
    if "multigol" in low:
        m = re.search(r"(\d+)\s*-\s*(\d+)", low)
        if not m:
            return None
        lo, hi = int(m.group(1)), int(m.group(2))
        return "WON" if lo <= total_goals <= hi else "LOST"

    # 6. Gol / NoGol (BTTS)
    if low.startswith("gol") or "(gg)" in low or low == "gg":
        return "WON" if (home_goals >= 1 and away_goals >= 1) else "LOST"
    if "nogol" in low or "no gol" in low or "(ng)" in low:
        return "WON" if (home_goals == 0 or away_goals == 0) else "LOST"

    # 7. Over / Under gol (squadra o partita)
    m = re.search(r"(over|under)\s+(\d+(?:\.\d+)?)", low)
    if m:
        side, line = m.group(1), float(m.group(2))
        if _team_in_label(low, home_team):
            val = home_goals
        elif _team_in_label(low, away_team):
            val = away_goals
        else:
            val = total_goals
        return "WON" if ((val > line) if side == "over" else (val < line)) else "LOST"

    return None


class RadarJournal:
    """Gestisce il diario persistente degli alert live, il settlement FT e l'Hit Rate per trigger."""

    def __init__(
        self,
        journal_path: Path = DEFAULT_JOURNAL_PATH,
        db_path: Optional[Path] = DEFAULT_DB_PATH,
    ):
        self.journal_path = Path(journal_path)
        self.db_path = Path(db_path) if db_path is not None else None
        self._records: List[Dict[str, Any]] = self._load()

    def _load(self) -> List[Dict[str, Any]]:
        if not self.journal_path.exists():
            return []
        try:
            data = json.loads(self.journal_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("alerts"), list):
                return data["alerts"]
            if isinstance(data, list):
                return data
        except Exception:
            pass
        return []

    def _save(self) -> None:
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "stats": self.compute_hit_rate_stats(),
            "alerts": self._records,
        }
        tmp = self.journal_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.journal_path)

    def _sync_sqlite(self, record: Dict[str, Any]) -> None:
        """Sincronizza il record su data/bagent.db solo se il DB esiste già localmente."""
        if self.db_path is None or not self.db_path.exists():
            return
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=5)
            try:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS live_radar_alerts (
                        alert_id TEXT PRIMARY KEY,
                        created_at TEXT,
                        fixture_id TEXT,
                        match_name TEXT,
                        league TEXT,
                        minute_at_alert INTEGER,
                        score_at_alert TEXT,
                        trigger_code TEXT,
                        primary_market TEXT,
                        estimated_probability_pct REAL,
                        live_odd REAL,
                        stake_pct REAL,
                        status TEXT,
                        final_score TEXT,
                        settled_at TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO live_radar_alerts (
                        alert_id, created_at, fixture_id, match_name, league,
                        minute_at_alert, score_at_alert, trigger_code, primary_market,
                        estimated_probability_pct, live_odd, stake_pct, status,
                        final_score, settled_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record["alert_id"],
                        record["created_at"],
                        record["fixture_id"],
                        record["match_name"],
                        record["league"],
                        record["minute_at_alert"],
                        record["score_at_alert"],
                        record["trigger_code"],
                        record["primary_market"],
                        record["estimated_probability_pct"],
                        record.get("live_odd"),
                        record["stake_pct"],
                        record["status"],
                        record.get("final_score") or "",
                        record.get("settled_at") or "",
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass

    @property
    def records(self) -> List[Dict[str, Any]]:
        return list(self._records)

    def record_alert(
        self,
        alert: LiveRadarAlert,
        home_team: str = "",
        away_team: str = "",
        live_odd: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Salva un nuovo alert nel diario (deduplicato per alert_id)."""
        alert_id = f"{alert.fixture_id}::{alert.trigger_code}::{alert.state_key or alert.minute}"
        for existing in self._records:
            if existing.get("alert_id") == alert_id:
                return existing

        if not home_team or not away_team:
            parts = alert.match_name.split(" vs ", 1)
            if len(parts) == 2:
                home_team = home_team or parts[0].strip()
                away_team = away_team or parts[1].strip()

        primary_market = alert.recommended_markets[0] if alert.recommended_markets else ""
        # I trigger difensivi (Hedge / Partita Morta) sono informativi, non pronostici da gradare
        initial_status = (
            "INFO"
            if alert.trigger_code in ("HEDGE_LAST_SELECTION", "DEAD_MATCH_STOP", "LIVE_DOUBLE_PAIR")
            else "PENDING"
        )
        rec = {
            "alert_id": alert_id,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "fixture_id": alert.fixture_id,
            "match_name": alert.match_name,
            "home_team": home_team,
            "away_team": away_team,
            "league": alert.league,
            "booking_code": alert.booking_code or "",
            "minute_at_alert": alert.minute,
            "score_at_alert": alert.current_score,
            "trigger_code": alert.trigger_code,
            "title": alert.title,
            "primary_market": primary_market,
            "recommended_markets": list(alert.recommended_markets),
            "estimated_probability_pct": alert.estimated_probability_pct,
            "live_odd": round(live_odd, 2) if live_odd is not None else None,
            "stake_pct": alert.recommended_stake_pct,
            "metrics_summary": alert.metrics_summary,
            "status": initial_status,
            "final_score": None,
            "settled_at": None,
        }
        self._records.append(rec)
        self._save()
        self._sync_sqlite(rec)
        return rec

    def settle_finished_matches(
        self,
        feed_rows: List[Dict[str, Any]],
        stats_fetcher: Optional[Callable[[str], Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Controlla tutte le gare con status '3' (Finale / FT) nel feed Flashscore
        e chiude automaticamente gli alert PENDING in WON / LOST / VOID.
        """
        finished_by_id: Dict[str, Dict[str, Any]] = {}
        for row in feed_rows:
            if str(row.get("status_code") or "") == "3":
                mid = str(row.get("match_id") or "")
                if mid:
                    finished_by_id[mid] = row

        if not finished_by_id:
            return []

        settled_now: List[Dict[str, Any]] = []
        stats_cache: Dict[str, Dict[str, Any]] = {}

        for rec in self._records:
            if rec.get("status") != "PENDING":
                continue
            fid = str(rec.get("fixture_id") or "")
            row = finished_by_id.get(fid)
            if not row:
                continue

            try:
                hg = int(str(row.get("home_score") or "").strip())
                ag = int(str(row.get("away_score") or "").strip())
            except ValueError:
                continue

            ht_h = _opt_int(row.get("ht_home"))
            ht_a = _opt_int(row.get("ht_away"))
            mkt = str(rec.get("primary_market") or "")
            needs_stats = any(k in mkt.lower() for k in ("corner", "angoli", "cartellin", "card"))

            hc = ac = h_cards = a_cards = None
            if needs_stats and stats_fetcher is not None:
                if fid not in stats_cache:
                    try:
                        stats_cache[fid] = stats_fetcher(fid) or {}
                    except Exception:
                        stats_cache[fid] = {}
                st = stats_cache[fid]
                hc = _opt_int(st.get("home_corners"))
                ac = _opt_int(st.get("away_corners"))
                hy = _opt_int(st.get("home_yellow"))
                ay = _opt_int(st.get("away_yellow"))
                hr = _opt_int(st.get("home_red")) or 0
                ar = _opt_int(st.get("away_red")) or 0
                if hy is not None and ay is not None:
                    h_cards = hy + hr
                    a_cards = ay + ar

            outcome = evaluate_market_outcome(
                market=mkt,
                home_team=str(rec.get("home_team") or ""),
                away_team=str(rec.get("away_team") or ""),
                home_goals=hg,
                away_goals=ag,
                ht_home_goals=ht_h,
                ht_away_goals=ht_a,
                home_corners=hc,
                away_corners=ac,
                home_cards=h_cards,
                away_cards=a_cards,
            )
            if outcome is None:
                outcome = "VOID"

            rec["status"] = outcome
            rec["final_score"] = f"{hg}-{ag}"
            rec["settled_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if hc is not None and ac is not None:
                rec["final_corners"] = f"{hc}-{ac}"
            if h_cards is not None and a_cards is not None:
                rec["final_cards"] = f"{h_cards}-{a_cards}"
            settled_now.append(rec)
            self._sync_sqlite(rec)

        if settled_now:
            self._save()
        return settled_now

    def compute_hit_rate_stats(self) -> Dict[str, Any]:
        """Calcola Hit Rate reale complessivo e suddiviso per trigger_code."""
        by_trigger: Dict[str, Dict[str, Any]] = {}
        tot_won = tot_lost = tot_pending = tot_void = 0

        for rec in self._records:
            st = rec.get("status", "PENDING")
            if st == "INFO":
                continue
            code = str(rec.get("trigger_code") or "UNKNOWN")
            bucket = by_trigger.setdefault(
                code,
                {"won": 0, "lost": 0, "pending": 0, "void": 0, "settled": 0, "hit_rate_pct": 0.0},
            )
            if st == "WON":
                bucket["won"] += 1
                tot_won += 1
            elif st == "LOST":
                bucket["lost"] += 1
                tot_lost += 1
            elif st == "VOID":
                bucket["void"] += 1
                tot_void += 1
            else:
                bucket["pending"] += 1
                tot_pending += 1

        for bucket in by_trigger.values():
            settled = bucket["won"] + bucket["lost"]
            bucket["settled"] = settled
            bucket["hit_rate_pct"] = round((bucket["won"] / settled) * 100.0, 1) if settled > 0 else 0.0

        tot_settled = tot_won + tot_lost
        return {
            "total_graded": tot_settled,
            "won": tot_won,
            "lost": tot_lost,
            "pending": tot_pending,
            "void": tot_void,
            "hit_rate_pct": round((tot_won / tot_settled) * 100.0, 1) if tot_settled > 0 else 0.0,
            "by_trigger": by_trigger,
        }

    def format_stats_telegram(self) -> str:
        s = self.compute_hit_rate_stats()
        lines = [
            "📊 <b>DIARIO LIVE RADAR — HIT RATE REALE</b>",
            f"• Chiuse: <b>{s['total_graded']}</b> (✅ {s['won']} | ❌ {s['lost']} | ⚪ {s['void']})",
            f"• In corso / Pending: <b>{s['pending']}</b>",
            f"• Hit Rate globale: <b>{s['hit_rate_pct']:.1f}%</b>",
        ]
        if s["by_trigger"]:
            lines.append("\n<b>Dettaglio per trigger:</b>")
            for code, b in sorted(s["by_trigger"].items()):
                lines.append(
                    f"• <code>{code}</code>: <b>{b['hit_rate_pct']:.1f}%</b> "
                    f"(✅{b['won']} ❌{b['lost']} ⏳{b['pending']})"
                )
        return "\n".join(lines)


def _opt_int(val: Any) -> Optional[int]:
    if val is None:
        return None
    txt = str(val).strip()
    if not txt or txt == "-":
        return None
    try:
        return int(float(txt))
    except ValueError:
        return None
