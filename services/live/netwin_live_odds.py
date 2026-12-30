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

DEFAULT_MIN_LIVE_ODD = 1.50
DEFAULT_MAX_LIVE_ODD = 2.30

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


@dataclass
class NetwinLiveSelectionMeta:
    """Metadati tecnici XSportDatastore per prenotazione 1-click live (`reserveTicket`)."""

    pal: int
    avv: int
    bid: int
    cid: int
    tid: int
    tourn_name: str
    desc_event: str
    ts: str
    alias: str
    is_live: bool
    cs: int
    h: int
    ce: int
    odd_int: int
    desc_bet: str
    desc_draw: str

    @property
    def odd_float(self) -> float:
        return round(self.odd_int / 100.0, 2)


@dataclass
class NetwinLiveMatchOdds:
    match_name: str
    home_team: str
    away_team: str
    suspended: bool = False
    markets: Dict[str, float] = field(default_factory=dict)
    source: str = "NETWIN"
    selections: Dict[str, NetwinLiveSelectionMeta] = field(default_factory=dict)


def parse_xsport_live_payload(payload: Any) -> Dict[str, NetwinLiveMatchOdds]:
    """Estrae quote live CALCIO (U/O, DC, GG/NG, Corner, Cartellini) da XSportDatastore.

    Supporta sia il formato live ufficiale `getMenuLiveGeneraleBatch` (`sps[id=1]/cts/tns/el`)
    sia il formato legacy `avs`, salvando anche i metadati tecnici per `reserveTicket`.
    """
    out: Dict[str, NetwinLiveMatchOdds] = {}
    # Lista di tuple: (event_dict, category_id, tournament_id, tournament_name)
    events: List[Tuple[Dict[str, Any], int, int, str]] = []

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
                cid = int(ct.get("id") or 0)
                for tn in ct.get("tns") or []:
                    if not isinstance(tn, dict):
                        continue
                    tid = int(tn.get("id") or 0)
                    tname = str((tn.get("dsl") or {}).get("IT") or "Calcio Live").strip()
                    for ev in tn.get("el") or []:
                        if isinstance(ev, dict):
                            events.append((ev, cid, tid, tname))

    # 2. Fallback formato legacy `avs` (e liste annidate)
    if not events:
        def _collect_avs(node: Any) -> None:
            if isinstance(node, list):
                for item in node:
                    _collect_avs(item)
            elif isinstance(node, dict):
                if isinstance(node.get("avs"), list):
                    for x in node["avs"]:
                        if isinstance(x, dict):
                            events.append((x, int(x.get("idc") or 0), int(x.get("idt") or 0), "Calcio Live"))
                for v in node.values():
                    if isinstance(v, (dict, list)):
                        _collect_avs(v)

        _collect_avs(payload)

    for ev, cid, tid, tname in events:
        dsl = ev.get("dsl") or {}
        raw_name = str(dsl.get("IT") or dsl.get("ORIGINAL_FROM_DB") or ev.get("descEvent") or "").strip()
        if not raw_name:
            continue
        parts = [p.strip() for p in re.split(r"\s+-\s+|\s+vs\.?\s+", raw_name, maxsplit=1)]
        home = parts[0]
        away = parts[1] if len(parts) == 2 else ""
        match_name = f"{home} vs {away}" if away else raw_name

        pal = int(ev.get("p") or 0)
        avv = int(ev.get("a") or 0)
        bid = int(ev.get("bid") or 0)
        ts = str(ev.get("ts") or "")
        alias = str(ev.get("al") or "")
        is_live = bool(ev.get("lv", True))

        # Stato sospensione evento
        suspended = bool(ev.get("sospeso") or ev.get("suspended") or str(ev.get("st") or "").upper() == "S")
        markets: Dict[str, float] = {}
        selections: Dict[str, NetwinLiveSelectionMeta] = {}
        has_any_active_quote = False

        def _store_market(mkt_key: str, q_val: float, scs_d: Dict[str, Any], eq_d: Dict[str, Any], q_int: int) -> None:
            markets[mkt_key] = q_val
            if pal > 0 and avv > 0:
                selections[mkt_key] = NetwinLiveSelectionMeta(
                    pal=pal,
                    avv=avv,
                    bid=bid,
                    cid=cid,
                    tid=tid,
                    tourn_name=tname,
                    desc_event=raw_name,
                    ts=ts,
                    alias=alias,
                    is_live=is_live,
                    cs=int(scs_d.get("cs") or 0),
                    h=int(scs_d.get("h") or 0),
                    ce=int(eq_d.get("ce") or 0),
                    odd_int=q_int,
                    desc_bet=str(scs_d.get("d") or "").strip(),
                    desc_draw=str((eq_d.get("dsl") or {}).get("IT") or "").strip(),
                )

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
                        _store_market(f"Under {spread} Gol", q, scs, eq, q_raw)
                    elif ce == 2 or eq_lbl.startswith("OVER"):
                        _store_market(f"Over {spread} Gol", q, scs, eq, q_raw)

                # Doppia Chance
                elif "DOPPIA CHANCE" in desc or desc == "DC" or cs in (4, 15):
                    if eq_lbl == "1X" or (not eq_lbl and ce == 1):
                        _store_market("1X Live", q, scs, eq, q_raw)
                    elif eq_lbl == "12" or (not eq_lbl and ce == 2):
                        _store_market("12 Live", q, scs, eq, q_raw)
                    elif eq_lbl == "X2" or (not eq_lbl and ce == 3):
                        _store_market("X2 Live", q, scs, eq, q_raw)

                # Gol / NoGol
                elif (cs in (18, 16, 20, 7990) or desc == "GG/NG" or "GOAL" in desc or "GOL/NOGOL" in desc) and h == 0:
                    if eq_lbl in ("GG", "GOL", "GOAL", "SI") or (not eq_lbl and ce == 1):
                        _store_market("Gol (GG)", q, scs, eq, q_raw)
                    elif eq_lbl in ("NG", "NOGOL", "NOGOAL", "NO") or (not eq_lbl and ce == 2):
                        _store_market("NoGol (NG)", q, scs, eq, q_raw)

                # Corner U/O
                elif ("CORNER" in desc or "ANGOLI" in desc) and h > 0:
                    spread = f"{h / 100.0:.1f}"
                    if ce == 1 or eq_lbl.startswith("UNDER"):
                        _store_market(f"Under {spread} Corner", q, scs, eq, q_raw)
                    elif ce == 2 or eq_lbl.startswith("OVER"):
                        _store_market(f"Over {spread} Corner", q, scs, eq, q_raw)

                # Cartellini U/O
                elif ("CARTELL" in desc or "CARD" in desc) and h > 0:
                    spread = f"{h / 100.0:.1f}"
                    if ce == 1 or eq_lbl.startswith("UNDER"):
                        _store_market(f"Under {spread} Cartellini", q, scs, eq, q_raw)
                    elif ce == 2 or eq_lbl.startswith("OVER"):
                        _store_market(f"Over {spread} Cartellini", q, scs, eq, q_raw)

                # MultiGol
                elif "MULTIGOL" in desc and eq_lbl:
                    _store_market(f"MultiGol {eq_lbl}", q, scs, eq, q_raw)

        key = _norm(match_name)
        if key:
            out[key] = NetwinLiveMatchOdds(
                match_name=match_name,
                home_team=home,
                away_team=away,
                suspended=suspended or (not has_any_active_quote),
                markets=markets,
                selections=selections,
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


def _match_quote_and_key(label: str, markets: Dict[str, float]) -> Tuple[Optional[float], Optional[str]]:
    low = (label or "").lower()
    for mk, q in markets.items():
        ml = mk.lower()
        if ml == low or ml in low:
            return q, mk
    # Matching per pattern standard (Over/Under gol, 1X, X2, Gol)
    m_ou = re.search(r"(over|under)\s+(\d+\.\d+)", low)
    if m_ou and "corner" not in low and "cartellin" not in low:
        key = f"{m_ou.group(1).capitalize()} {m_ou.group(2)} Gol"
        if key in markets:
            return markets[key], key
    if low.startswith("1x") and "1X Live" in markets:
        return markets["1X Live"], "1X Live"
    if low.startswith("x2") and "X2 Live" in markets:
        return markets["X2 Live"], "X2 Live"
    if ("gol (gg)" in low or low == "gol") and "Gol (GG)" in markets:
        return markets["Gol (GG)"], "Gol (GG)"
    return None, None


def _match_quote_for_market(label: str, markets: Dict[str, float]) -> Optional[float]:
    q, _ = _match_quote_and_key(label, markets)
    return q


def _build_single_selection_dict(
    meta: NetwinLiveSelectionMeta,
    stake: float,
    amount_cents: int,
    pot_win_cents: int,
    container: str,
    is_live_flag: Optional[bool] = None,
) -> Dict[str, Any]:
    live_bool = bool(meta.is_live if is_live_flag is None else is_live_flag)
    tourn_slug = re.sub(r"[^a-z0-9]+", "-", meta.tourn_name.lower()).strip("-") or "live"
    ev_slug = re.sub(r"[^a-z0-9]+", "-", meta.desc_event.lower()).strip("-") or "match"
    return {
        "pal": int(meta.pal),
        "avv": int(meta.avv),
        "banker": False,
        "descEvent": meta.desc_event,
        "isLive": live_bool,
        "bets": [
            {
                "scomSogei": int(meta.cs),
                "handicap": str(meta.h),
                "draw": int(meta.ce),
                "odd": str(meta.odd_int),
                "legabile": True,
                "combinationType": 0,
                "amount": amount_cents if container == "single" else 0,
                "printableAmount": f"{stake:.2f}" if container == "single" else "0.00",
                "descBet": meta.desc_bet,
                "descDraw": meta.desc_draw,
                "potentialWinning": pot_win_cents if container == "single" else 0,
                "stakeTaxedAmount": 0,
                "stakeTaxedPotWin": 0,
                "selectionTaxes": 0,
            }
        ],
        "alias": meta.alias,
        "descSport": "Calcio",
        "descTournament": meta.tourn_name,
        "sportId": 1,
        "tournamentId": int(meta.tid),
        "timestamp": meta.ts,
        "matchData": {
            "urlPath": f"calcio/{tourn_slug}/{ev_slug}_1_{meta.cid}_{meta.tid}_{meta.pal}_{meta.avv}",
            "urlPathSeo": f"calcio/{tourn_slug}/{ev_slug}",
            "urlPathSeoSettings": {"nf": True},
            "isLive": live_bool,
            "sportRef": 1,
            "categoryRef": int(meta.cid),
            "tournamentRef": int(meta.tid),
            "id": int(meta.bid),
        },
    }


def build_live_multi_reserve_payload(
    metas: List[NetwinLiveSelectionMeta],
    stake_eur: float = 4.0,
    container: str = "multibets",
    odd_variation: str = "NEVER",
    is_live_flag: Optional[bool] = None,
) -> Dict[str, Any]:
    """Costruisce il payload JSON canonico per `XSportDatastore/reserveTicket` su 1 o più selezioni live."""
    if not metas:
        raise ValueError("Almeno una selezione richiesta per reserveTicket")
    stake = max(2.0, round(float(stake_eur), 2))
    amount_cents = int(round(stake * 100))
    total_odd = 1.0
    for m in metas:
        total_odd *= m.odd_float
    total_odd_rounded = round(total_odd, 2)
    pot_win_cents = int(round(amount_cents * total_odd_rounded))

    eff_container = "multibets" if len(metas) > 1 else container
    sels = [
        _build_single_selection_dict(
            m, stake=stake, amount_cents=amount_cents, pot_win_cents=pot_win_cents,
            container=eff_container, is_live_flag=is_live_flag,
        )
        for m in metas
    ]

    return {
        "selections": sels,
        "totalDraws": len(sels),
        "userSystemSelections": {},
        "calculatedSystemData": {},
        "selectedContainer": eff_container,
        "potentialWinning": pot_win_cents,
        "amountSystem": 0,
        "originalSystemAmountDigited": 0,
        "amountMulti": amount_cents if eff_container == "multibets" else 0,
        "amountSingle": amount_cents if eff_container == "single" else 0,
        "totalCombs": 1,
        "betOnAll": 0,
        "betOnAllEnabled": False,
        "multipleBonus": None,
        "multipleTaxedBonus": None,
        "oddVariation": odd_variation,
        "splitAmount": 0,
        "printableSplitAmount": 0,
        "printableAmountMulti": f"{stake:.2f}" if eff_container == "multibets" else "0.00",
        "printableAmountSingle": f"{stake:.2f}" if eff_container == "single" else "0.00",
        "printableAmountSystem": "0.00",
        "printableBetOnAll": "0.00",
        "minPotentialWinning": 0,
        "maxPotentialWinning": 0,
        "totalOdd": f"{total_odd_rounded:.2f}",
        "totalTaxAmount": 0,
        "bankedSelNumber": 0,
        "stakeTaxedAmountSingle": 0,
        "stakeTaxedAmountMulti": 0,
        "stakeTaxedAmountSystem": 0,
        "stakeTaxedPotentialWinning": 0,
        "stakeTaxedMaxPotentialWinning": 0,
        "stakeTaxedMinPotentialWinning": 0,
        "vipSystemData": None,
        "playabilityIssue": False,
    }


def build_live_reserve_payload(
    meta: NetwinLiveSelectionMeta,
    stake_eur: float = 6.0,
    container: str = "multibets",
    odd_variation: str = "ALL",
) -> Dict[str, Any]:
    """Costruisce il payload JSON canonico per `XSportDatastore/reserveTicket` su singola selezione live."""
    return build_live_multi_reserve_payload(
        [meta], stake_eur=stake_eur, container=container, odd_variation=odd_variation
    )


def reserve_live_multi_selection(
    metas: List[NetwinLiveSelectionMeta],
    stake_eur: float = 4.0,
    system_code: str = "WINBET",
    timeout_sec: int = 4,
) -> Tuple[Optional[str], float, str]:
    """Genera un codice prenotazione Netwin 1-click per 1 o più selezioni live (~100-200 ms)."""
    if not metas:
        return None, 0.0, "nessuna selezione"
    total_odd = 1.0
    for m in metas:
        total_odd *= m.odd_float
    total_odd = round(total_odd, 2)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": XSPORT_REFERER,
        "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
    }

    last_err = "nessuna risposta"
    sc_order = list(dict.fromkeys([system_code, "WINBET", "EPLAY24"]))
    attempts = [(sc_order[0], "multibets", "NEVER", True)]
    if len(metas) == 1:
        attempts.append((sc_order[0], "single", "NEVER", True))
    attempts.append((sc_order[0], "multibets", "NEVER", False))
    if len(sc_order) > 1:
        attempts.append((sc_order[1], "multibets", "NEVER", True))

    for sc, container, odd_var, is_live_flag in attempts:
        url = f"{XSPORT_BASE}/reserveTicket?systemCode={sc}&lingua=IT&phoneNumber=&hash=&token="
        payload = build_live_multi_reserve_payload(
            metas, stake_eur=stake_eur, container=container, odd_variation=odd_var, is_live_flag=is_live_flag
        )
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, context=_SSL_CTX, timeout=timeout_sec) as r:
                raw = r.read().decode("utf-8", errors="ignore")
                data = json.loads(raw) if raw else {}
                obj = data.get("object")
                if isinstance(obj, dict) and obj.get("reservationCode"):
                    return str(obj["reservationCode"]), total_odd, f"OK ({sc}/{container}/live={is_live_flag})"
                if isinstance(obj, str) and obj.strip():
                    return obj.strip(), total_odd, f"OK ({sc}/{container}/live={is_live_flag})"
                last_err = f"{sc} code={data.get('code')} msg={data.get('description') or data.get('message') or raw[:160]}"
        except urllib.error.HTTPError as he:
            err_body = ""
            try:
                err_body = he.read().decode("utf-8", errors="ignore")[:180].strip()
            except Exception:
                pass
            last_err = f"{sc}/{container}/live={is_live_flag} -> HTTP {he.code} {err_body}".strip()
            if he.code == 403:
                break
        except Exception as exc:
            last_err = str(exc)
    return None, total_odd, last_err


def reserve_live_selection(
    meta: NetwinLiveSelectionMeta,
    stake_eur: float = 6.0,
    system_code: str = "WINBET",
    timeout_sec: int = 4,
) -> Tuple[Optional[str], str]:
    """Genera un codice prenotazione Netwin 1-click su singola selezione live (~100 ms)."""
    code, _odd, detail = reserve_live_multi_selection(
        [meta], stake_eur=stake_eur, system_code=system_code, timeout_sec=timeout_sec
    )
    return code, detail


@dataclass
class _LiveDoubleSlot:
    fixture_id: str
    match_name: str
    home_team: str
    away_team: str
    league: str
    minute: int
    score: str
    market_key: str
    market_label: str
    prob_pct: float
    meta: NetwinLiveSelectionMeta
    created_ts: float


class LiveDoublePairer:
    """Accoppia automaticamente 2 selezioni live di partite DIVERSE che scattano entro `window_sec` (default 5 min)
    e genera un codice prenotazione Netwin per la Doppia Live (2 selezioni ortogonali, quota >= 2.25).
    """

    def __init__(self, window_sec: int = 300):
        self.window_sec = max(60, int(window_sec))
        self._recent: List[_LiveDoubleSlot] = []
        self._emitted_pairs: set = set()

    def register_and_pair(
        self,
        alert: LiveRadarAlert,
        home_team: str,
        away_team: str,
        market_key: str,
        market_label: str,
        meta: NetwinLiveSelectionMeta,
        live_book: Dict[str, NetwinLiveMatchOdds],
        min_odd: float = DEFAULT_MIN_LIVE_ODD,
        max_odd: float = DEFAULT_MAX_LIVE_ODD,
        auto_book: bool = True,
        stake_eur: float = 4.0,
        now_ts: Optional[float] = None,
    ) -> Optional[LiveRadarAlert]:
        """Registra una selezione live valida e, se ne esiste un'altra di una partita diversa entro 5', emette la Doppia Live."""
        now = time.time() if now_ts is None else float(now_ts)
        self._recent = [s for s in self._recent if (now - s.created_ts) <= self.window_sec]

        # Evita di tenere duplicati della stessa partita nello slot buffer
        self._recent = [s for s in self._recent if s.fixture_id != alert.fixture_id]

        current = _LiveDoubleSlot(
            fixture_id=alert.fixture_id,
            match_name=alert.match_name,
            home_team=home_team,
            away_team=away_team,
            league=alert.league,
            minute=alert.minute,
            score=alert.current_score,
            market_key=market_key,
            market_label=market_label,
            prob_pct=alert.estimated_probability_pct,
            meta=meta,
            created_ts=now,
        )

        # Cerca il miglior partner ortogonale (partita diversa, ancora live e quotato in banda sul book corrente)
        best_partner: Optional[Tuple[_LiveDoubleSlot, NetwinLiveSelectionMeta]] = None
        for prev in reversed(self._recent):
            if prev.fixture_id == current.fixture_id:
                continue
            if prev.meta.pal == current.meta.pal and prev.meta.avv == current.meta.avv:
                continue
            pair_key = frozenset((prev.fixture_id, current.fixture_id))
            if pair_key in self._emitted_pairs:
                continue

            # Ri-verifica quota freschissima dal live_book corrente (se presente)
            fresh_meta = prev.meta
            if live_book:
                prev_odds = find_match_live_odds(prev.home_team, prev.away_team, live_book)
                if prev_odds is None or prev_odds.suspended:
                    continue
                if prev.market_key not in prev_odds.selections:
                    continue
                fresh_meta = prev_odds.selections[prev.market_key]
                if not (min_odd <= fresh_meta.odd_float <= max_odd):
                    continue

            best_partner = (prev, fresh_meta)
            break

        self._recent.append(current)
        if best_partner is None:
            return None

        prev, fresh_meta1 = best_partner
        pair_key = frozenset((prev.fixture_id, current.fixture_id))
        self._emitted_pairs.add(pair_key)

        total_odd = round(fresh_meta1.odd_float * current.meta.odd_float, 2)
        combined_prob = round((prev.prob_pct / 100.0) * (current.prob_pct / 100.0) * 100.0, 1)

        booking_code = ""
        if auto_book:
            code, booked_odd, _detail = reserve_live_multi_selection(
                [fresh_meta1, current.meta], stake_eur=stake_eur
            )
            if code:
                booking_code = code
                total_odd = booked_odd

        elapsed_min = max(0, int(round((now - prev.created_ts) / 60.0)))
        timing_txt = "stesso ciclo" if elapsed_min == 0 else f"entro {elapsed_min} min"

        return LiveRadarAlert(
            fixture_id=f"DOUBLE::{min(prev.fixture_id, current.fixture_id)}::{max(prev.fixture_id, current.fixture_id)}",
            match_name=f"{prev.match_name}  +  {current.match_name}",
            league="DOPPIA LIVE (2 partite Tier-1)",
            minute=current.minute,
            current_score=f"{prev.score} / {current.score}",
            trigger_code="LIVE_DOUBLE_PAIR",
            title="DOPPIA LIVE CONGIUNTA (2 SELEZIONI)",
            urgency="🎟️🔥 DOPPIA LIVE PRONTA",
            recommended_markets=[
                f"1) {prev.match_name} ({prev.minute}' · {prev.score}) -> {prev.market_label} @ {fresh_meta1.odd_float:.2f} [NETWIN]",
                f"2) {current.match_name} ({current.minute}' · {current.score}) -> {current.market_label} @ {current.meta.odd_float:.2f} [NETWIN]",
                f"Quota Totale Doppia: @ {total_odd:.2f}",
            ],
            estimated_probability_pct=combined_prob,
            recommended_stake_pct=0.02,  # Max 2% bankroll sulla doppia live
            metrics_summary=f"2 segnali live ortogonali ({timing_txt}) | Quota totale @{total_odd:.2f}",
            rationale=(
                f"Due segnali live indipendenti rilevati in contemporanea ({timing_txt}), "
                f"entrambi verificati su Netwin con quota singola >= {min_odd:.2f} e probabilità >= 70%."
            ),
            state_key=f"{prev.fixture_id}_{current.fixture_id}",
            booking_code=booking_code,
            booking_odd=total_odd,
        )

    def prune(self, active_fixture_ids: set) -> None:
        self._recent = [s for s in self._recent if s.fixture_id in active_fixture_ids]


def filter_alerts_by_live_odds_band(
    alerts: List[LiveRadarAlert],
    match_odds: Optional[NetwinLiveMatchOdds],
    min_odd: float = DEFAULT_MIN_LIVE_ODD,
    max_odd: float = DEFAULT_MAX_LIVE_ODD,
    strict: bool = False,
    auto_book: bool = False,
    stake_eur: float = 6.0,
) -> Tuple[List[LiveRadarAlert], Dict[str, Optional[float]]]:
    """
    Aggancia le quote live reali Netwin agli alert e filtra la banda giocabile [min_odd, max_odd].
    - I trigger difensivi (HEDGE_LAST_SELECTION, DEAD_MATCH_STOP) passano sempre.
    - Se la partita risulta sospesa su Netwin, sopprime i trigger offensivi.
    - Se un mercato ha quota reale trovata su Netwin < min_odd (es. 1.30) o > max_odd,
      quel mercato viene scartato; se nessun mercato resta in banda, l'alert viene scartato.
    - Se `auto_book=True`, genera il codice prenotazione Netwin 1-click (~0.3s) per il
      miglior mercato in banda e lo allega a `alert.booking_code`.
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
        first_mkt_key: Optional[str] = None
        saw_priced_market = False

        for mkt in alert.recommended_markets:
            q, mk_key = _match_quote_and_key(mkt, match_odds.markets)
            if q is None:
                unpriced_markets.append(mkt)
                continue
            saw_priced_market = True
            if min_odd <= q <= max_odd:
                in_band_markets.append(f"{mkt} @ {q:.2f} [NETWIN]")
                if first_odd is None:
                    first_odd = q
                    first_mkt_key = mk_key

        if in_band_markets:
            # Mercati in banda reale davanti, eventuali specialistici non quotati nel feed a seguire
            alert.recommended_markets = in_band_markets + ([] if strict else unpriced_markets)
            if auto_book and first_mkt_key and first_mkt_key in match_odds.selections:
                meta = match_odds.selections[first_mkt_key]
                code, _ = reserve_live_selection(meta, stake_eur=stake_eur)
                if code:
                    alert.booking_code = code
                    alert.booking_odd = first_odd
            kept.append(alert)
            primary_odds[aid] = first_odd
        elif not saw_priced_market and not strict:
            kept.append(alert)
            primary_odds[aid] = None
        # Altrimenti: quote reali presenti ma tutte fuori banda (es. < 1.50 o > 2.30) -> SCARTA!

    return kept, primary_odds
