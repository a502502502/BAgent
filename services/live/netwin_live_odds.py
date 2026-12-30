"""
services/live/netwin_live_odds.py — Aggancio quote live reali Netwin (XSportDatastore)
e filtro banda giocabile 1.35 - 2.10 (nessuna quota stracciata o mercato sospeso).

Funziona da IP italiano (PC locale / Raspberry Pi) interrogando XSportDatastore live
o leggendo la cache locale `data/netwin_inplay_cache.json`. In caso di blocco geo/rete
degrada in modo pulito senza bloccare il Live Radar.
"""

from __future__ import annotations

import json
import re
import ssl
import time
import unicodedata
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from services.live.live_momentum_sniper import LiveRadarAlert

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_INPLAY_CACHE = ROOT / "data" / "netwin_inplay_cache.json"
XSPORT_BASE = "https://www.netwin.it/XSportDatastore"
XSPORT_REFERER = "https://www.netwin.it/xsportapp/xsport_desktop/"

DEFAULT_MIN_LIVE_ODD = 1.35
DEFAULT_MAX_LIVE_ODD = 2.10

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


@dataclass
class NetwinLiveMatchOdds:
    match_name: str
    home_team: str
    away_team: str
    suspended: bool = False
    markets: Dict[str, float] = field(default_factory=dict)
    source: str = "NETWIN"


def parse_xsport_live_payload(payload: Any) -> Dict[str, NetwinLiveMatchOdds]:
    """Estrae quote live CALCIO (U/O, DC, GG/NG, Corner, Cartellini) da XSportDatastore.

    Supporta sia il formato live ufficiale `getMenuLiveGeneraleBatch` (`sps[id=1]/cts/tns/el`)
    sia il formato legacy `avs`.
    """
    out: Dict[str, NetwinLiveMatchOdds] = {}
    events: List[Dict[str, Any]] = []

    # 1. Formato live ufficiale getMenuLiveGeneraleBatch / getMenuLiveGenerale:
    #    sps -> sport(id==1 CALCIO) -> cts -> tns -> el
    if isinstance(payload, dict) and isinstance(payload.get("sps"), list):
        for sp in payload["sps"]:
            if not isinstance(sp, dict):
                continue
            sp_id = sp.get("id")
            sp_name = str((sp.get("dsl") or {}).get("IT") or "").upper()
            if sp_id not in (1, "1") and "CALCIO" not in sp_name:
                continue
            for ct in sp.get("cts") or []:
                if not isinstance(ct, dict):
                    continue
                for tn in ct.get("tns") or []:
                    if not isinstance(tn, dict):
                        continue
                    for ev in tn.get("el") or []:
                        if isinstance(ev, dict):
                            events.append(ev)

    # 2. Fallback formato legacy `avs` (e liste annidate)
    if not events:
        def _collect_avs(node: Any) -> None:
            if isinstance(node, list):
                for item in node:
                    _collect_avs(item)
            elif isinstance(node, dict):
                if isinstance(node.get("avs"), list):
                    events.extend(x for x in node["avs"] if isinstance(x, dict))
                for v in node.values():
                    if isinstance(v, (dict, list)):
                        _collect_avs(v)

        _collect_avs(payload)

    for ev in events:
        dsl = ev.get("dsl") or {}
        raw_name = str(dsl.get("IT") or dsl.get("ORIGINAL_FROM_DB") or ev.get("descEvent") or "").strip()
        if not raw_name:
            continue
        parts = [p.strip() for p in re.split(r"\s+-\s+|\s+vs\.?\s+", raw_name, maxsplit=1)]
        home = parts[0]
        away = parts[1] if len(parts) == 2 else ""
        match_name = f"{home} vs {away}" if away else raw_name

        # Stato sospensione evento
        suspended = bool(ev.get("sospeso") or ev.get("suspended") or str(ev.get("st") or "").upper() == "S")
        markets: Dict[str, float] = {}
        has_any_active_quote = False

        for scs in ev.get("scs") or []:
            if not isinstance(scs, dict):
                continue
            desc = str(scs.get("d") or "").upper().strip()
            h = int(scs.get("h") or 0)
            cs = scs.get("cs")
            eqs = scs.get("eqs") or []

            for eq in eqs:
                if not isinstance(eq, dict):
                    continue
                ce = eq.get("ce")
                q_raw = int(eq.get("q") or 0)
                if q_raw <= 101:
                    continue
                has_any_active_quote = True
                q = round(q_raw / 100.0, 2)
                eq_lbl = str((eq.get("dsl") or {}).get("IT") or "").upper().strip()

                # Under/Over gol
                if (
                    (cs == 7989 or "U/O" in desc or "UNDER/OVER" in desc or "UNDER OVER" in desc)
                    and 50 <= h <= 850
                    and "CORNER" not in desc
                    and "ANGOL" not in desc
                    and "CARTELL" not in desc
                    and "CARD" not in desc
                ):
                    spread = f"{h / 100.0:.1f}"
                    if ce == 1 or eq_lbl.startswith("UNDER"):
                        markets[f"Under {spread} Gol"] = q
                    elif ce == 2 or eq_lbl.startswith("OVER"):
                        markets[f"Over {spread} Gol"] = q

                # Doppia Chance
                elif "DOPPIA CHANCE" in desc or desc == "DC" or cs in (4, 15):
                    if eq_lbl == "1X" or (not eq_lbl and ce == 1):
                        markets["1X Live"] = q
                    elif eq_lbl == "12" or (not eq_lbl and ce == 2):
                        markets["12 Live"] = q
                    elif eq_lbl == "X2" or (not eq_lbl and ce == 3):
                        markets["X2 Live"] = q

                # Gol / NoGol
                elif (cs in (18, 16, 20, 7990) or desc == "GG/NG" or "GOAL" in desc or "GOL/NOGOL" in desc) and h == 0:
                    if eq_lbl in ("GG", "GOL", "GOAL", "SI") or (not eq_lbl and ce == 1):
                        markets["Gol (GG)"] = q
                    elif eq_lbl in ("NG", "NOGOL", "NOGOAL", "NO") or (not eq_lbl and ce == 2):
                        markets["NoGol (NG)"] = q

                # Corner U/O
                elif ("CORNER" in desc or "ANGOLI" in desc) and h > 0:
                    spread = f"{h / 100.0:.1f}"
                    if ce == 1 or eq_lbl.startswith("UNDER"):
                        markets[f"Under {spread} Corner"] = q
                    elif ce == 2 or eq_lbl.startswith("OVER"):
                        markets[f"Over {spread} Corner"] = q

                # Cartellini U/O
                elif ("CARTELL" in desc or "CARD" in desc) and h > 0:
                    spread = f"{h / 100.0:.1f}"
                    if ce == 1 or eq_lbl.startswith("UNDER"):
                        markets[f"Under {spread} Cartellini"] = q
                    elif ce == 2 or eq_lbl.startswith("OVER"):
                        markets[f"Over {spread} Cartellini"] = q

                # MultiGol
                elif "MULTIGOL" in desc and eq_lbl:
                    markets[f"MultiGol {eq_lbl}"] = q

        key = _norm(match_name)
        if key:
            out[key] = NetwinLiveMatchOdds(
                match_name=match_name,
                home_team=home,
                away_team=away,
                suspended=suspended or (not has_any_active_quote),
                markets=markets,
            )

    return out


DEFAULT_ENDPOINTS_CACHE = ROOT / "data" / "netwin_live_endpoints.json"
XSPORT_APP_URL = "https://www.netwin.it/xsportapp/xsport_desktop/"


class NetwinLiveOddsProvider:
    """Recupera il book live Netwin con auto-discovery endpoint e backoff su geo-block."""

    LIVE_BASES = (
        "https://www.netwin.it/XSportDatastore",
    )

    LIVE_ENDPOINTS = (
        "getMenuLiveGeneraleBatch?systemCode={sc}&lingua=IT&hash=&sportId=1",
        "getMenuLiveGenerale?systemCode={sc}&lingua=IT&hash=&sportId=1",
        "getMenuLiveSingleMatchPage?systemCode={sc}&lingua=IT&hash=&sportId=1",
    )

    def __init__(
        self,
        cache_path: Path = DEFAULT_INPLAY_CACHE,
        endpoints_cache_path: Path = DEFAULT_ENDPOINTS_CACHE,
        cache_ttl_sec: int = 120,
        timeout_sec: int = 8,
    ):
        self.cache_path = Path(cache_path)
        self.endpoints_cache_path = Path(endpoints_cache_path)
        self.cache_ttl_sec = cache_ttl_sec
        self.timeout_sec = timeout_sec
        self.last_status: str = "non inizializzato"
        self._blocked_until: float = 0.0

    def _headers(self) -> Dict[str, str]:
        return {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Referer": XSPORT_REFERER,
            "Accept": "application/json, text/plain, */*",
        }

    def _load_saved_urls(self) -> List[str]:
        if not self.endpoints_cache_path.exists():
            return []
        try:
            data = json.loads(self.endpoints_cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return [str(u) for u in (data.get("live_urls") or []) if isinstance(u, str) and u.startswith("http")]
        except Exception:
            pass
        return []

    def save_working_url(self, url: str) -> None:
        try:
            self.endpoints_cache_path.parent.mkdir(parents=True, exist_ok=True)
            existing = self._load_saved_urls()
            if url not in existing:
                existing.insert(0, url)
            self.endpoints_cache_path.write_text(
                json.dumps({"live_urls": existing[:10], "updated_at": int(time.time())}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _try_url(self, url: str) -> Tuple[Optional[Dict[str, NetwinLiveMatchOdds]], int]:
        req = urllib.request.Request(url, headers=self._headers())
        try:
            with urllib.request.urlopen(req, context=_SSL_CTX, timeout=self.timeout_sec) as r:
                raw = r.read().decode("utf-8", errors="ignore")
                if len(raw) > 50 and ('"sps"' in raw or '"el"' in raw or '"avs"' in raw):
                    parsed = parse_xsport_live_payload(json.loads(raw))
                    if parsed:
                        return parsed, int(getattr(r, "status", 200))
                return None, int(getattr(r, "status", 200))
        except urllib.error.HTTPError as he:
            return None, int(he.code)
        except Exception:
            return None, 0

    def fetch_live_odds(self, force: bool = False) -> Dict[str, NetwinLiveMatchOdds]:
        """Alias compatibile per fetch_live_book."""
        if force:
            self._blocked_until = 0.0
        return self.fetch_live_book()

    def fetch_live_book(self) -> Dict[str, NetwinLiveMatchOdds]:
        """Ritorna il book live disponibile (cache fresca, endpoint salvati o XSport/XLive)."""
        # 1. Prova prima la cache locale in-play se aggiornata di recente
        cached = self._load_fresh_cache()
        if cached:
            self.last_status = f"cache locale ({len(cached)} gare)"
            return cached

        # 2. Se abbiamo appena ricevuto 403 Cloudflare (es. IP estero), evita martellamento
        now = time.time()
        if now < self._blocked_until:
            return {}

        saw_403 = False

        # 3. Prova prima gli endpoint live già verificati (es. da scripts/probe_netwin_live.py)
        for saved_url in self._load_saved_urls():
            parsed, code = self._try_url(saved_url)
            if parsed:
                self.last_status = f"Netwin live OK ({len(parsed)} gare)"
                return parsed
            if code == 403:
                saw_403 = True
                break

        # 4. Scansiona gli endpoint noti (EPLAY24 primario su Netwin, poi WINBET)
        if not saw_403:
            for base in self.LIVE_BASES:
                for sc in ("EPLAY24", "WINBET"):
                    for ep_tpl in self.LIVE_ENDPOINTS:
                        url = f"{base}/{ep_tpl.format(sc=sc)}"
                        parsed, code = self._try_url(url)
                        if parsed:
                            self.save_working_url(url)
                            self.last_status = f"Netwin live OK ({len(parsed)} gare, {sc})"
                            return parsed
                        if code == 403:
                            saw_403 = True
                            break
                    if saw_403:
                        break
                if saw_403:
                    break

        if saw_403:
            self._blocked_until = now + 300.0
            self.last_status = "geo-block 403 (eseguire da IP italiano)"
        else:
            self.last_status = "nessuna quota live esposta (lancia scripts/probe_netwin_live.py)"
        return {}

    def _load_fresh_cache(self) -> Dict[str, NetwinLiveMatchOdds]:
        if not self.cache_path.exists():
            return {}
        try:
            age = time.time() - self.cache_path.stat().st_mtime
            if age > self.cache_ttl_sec:
                return {}
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "matches" in data:
                book: Dict[str, NetwinLiveMatchOdds] = {}
                for m in data["matches"]:
                    name = str(m.get("match_name") or "").strip()
                    if not name:
                        continue
                    book[_norm(name)] = NetwinLiveMatchOdds(
                        match_name=name,
                        home_team=str(m.get("home_team") or ""),
                        away_team=str(m.get("away_team") or ""),
                        suspended=bool(m.get("suspended", False)),
                        markets={k: float(v) for k, v in (m.get("markets") or {}).items() if float(v or 0) > 1.01},
                    )
                return book
            return parse_xsport_live_payload(data)
        except Exception:
            return {}


def find_match_live_odds(
    home_team: str,
    away_team: str,
    live_book: Dict[str, NetwinLiveMatchOdds],
) -> Optional[NetwinLiveMatchOdds]:
    if not live_book:
        return None
    direct = live_book.get(_norm(f"{home_team} vs {away_team}"))
    if direct is not None:
        return direct
    h_toks = [t for t in _norm(home_team).split() if len(t) >= 4]
    a_toks = [t for t in _norm(away_team).split() if len(t) >= 4]
    if not h_toks or not a_toks:
        return None
    for k, entry in live_book.items():
        if any(t in k for t in h_toks) and any(t in k for t in a_toks):
            return entry
    return None


def _match_quote_for_market(label: str, markets: Dict[str, float]) -> Optional[float]:
    low = (label or "").lower()
    for mk, q in markets.items():
        ml = mk.lower()
        if ml == low or ml in low:
            return q
    # Matching per pattern standard (Over/Under gol, 1X, X2, Gol)
    m_ou = re.search(r"(over|under)\s+(\d+\.\d+)", low)
    if m_ou and "corner" not in low and "cartellin" not in low:
        key = f"{m_ou.group(1).capitalize()} {m_ou.group(2)} Gol"
        if key in markets:
            return markets[key]
    if low.startswith("1x") and "1X Live" in markets:
        return markets["1X Live"]
    if low.startswith("x2") and "X2 Live" in markets:
        return markets["X2 Live"]
    if ("gol (gg)" in low or low == "gol") and "Gol (GG)" in markets:
        return markets["Gol (GG)"]
    return None


def filter_alerts_by_live_odds_band(
    alerts: List[LiveRadarAlert],
    match_odds: Optional[NetwinLiveMatchOdds],
    min_odd: float = DEFAULT_MIN_LIVE_ODD,
    max_odd: float = DEFAULT_MAX_LIVE_ODD,
    strict: bool = False,
) -> Tuple[List[LiveRadarAlert], Dict[str, Optional[float]]]:
    """
    Aggancia le quote live reali Netwin agli alert e filtra la banda giocabile [min_odd, max_odd].
    - I trigger difensivi (HEDGE_LAST_SELECTION, DEAD_MATCH_STOP) passano sempre.
    - Se la partita risulta sospesa su Netwin, sopprime i trigger offensivi.
    - Se un mercato ha quota reale trovata su Netwin < min_odd (es. 1.12) o > max_odd,
      quel mercato viene scartato; se nessun mercato resta in banda, l'alert viene scartato.
    """
    kept: List[LiveRadarAlert] = []
    primary_odds: Dict[str, Optional[float]] = {}

    for alert in alerts:
        aid = f"{alert.fixture_id}::{alert.trigger_code}::{alert.state_key or alert.minute}"
        if alert.trigger_code in ("HEDGE_LAST_SELECTION", "DEAD_MATCH_STOP"):
            kept.append(alert)
            primary_odds[aid] = None
            continue

        if match_odds is None:
            if strict:
                continue
            kept.append(alert)
            primary_odds[aid] = None
            continue

        if match_odds.suspended:
            continue

        in_band_markets: List[str] = []
        unpriced_markets: List[str] = []
        first_odd: Optional[float] = None
        saw_priced_market = False

        for mkt in alert.recommended_markets:
            q = _match_quote_for_market(mkt, match_odds.markets)
            if q is None:
                unpriced_markets.append(mkt)
                continue
            saw_priced_market = True
            if min_odd <= q <= max_odd:
                in_band_markets.append(f"{mkt} @ {q:.2f} [NETWIN]")
                if first_odd is None:
                    first_odd = q

        if in_band_markets:
            # Mercati in banda reale davanti, eventuali specialistici non quotati nel feed a seguire
            alert.recommended_markets = in_band_markets + ([] if strict else unpriced_markets)
            kept.append(alert)
            primary_odds[aid] = first_odd
        elif not saw_priced_market and not strict:
            kept.append(alert)
            primary_odds[aid] = None
        # Altrimenti: quote reali presenti ma tutte fuori banda (es. 1.12 o > 2.10) -> SCARTA!

    return kept, primary_odds
