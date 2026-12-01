"""
services/football/team_league_resolver.py — Registro Autorevole Squadra -> Lega 2026/27.

Analogo a `PlayerRegistryResolver`: gestisce e carica la tabella `team_league_2026` in
`data/bagent.db`, normalizzando tutti gli alias tramite `_fold_team` e `_KNOWN_TEAM_ALIASES`,
così che validatore e builder usino una mappa squadra->lega reale in produzione senza
affidarsi ciecamente alla stringa `tournament` del feed quote.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

logger = logging.getLogger("BAgent.TeamLeagueResolver")

ROOT = Path(__file__).resolve().parent.parent.parent
DB_PATH = ROOT / "data" / "bagent.db"

# Override verificati stagione 2026/27 (priorità massima rispetto a CSV/feed corrotti).
# Garantisce che club di seconda divisione o riserve (es. Coventry City, Ipswich Town -> Championship)
# non vengano mai classificati come Premier League / Tier 1 in produzione.
VERIFIED_LEAGUE_OVERRIDES_2026: Dict[str, Tuple[str, int, str]] = {
    # Championship (Tier 2 — fuori perimetro Regola #56)
    "Coventry City": ("Championship", 2, "VERIFIED_2026_27_OVERRIDE"),
    "Coventry": ("Championship", 2, "VERIFIED_2026_27_OVERRIDE"),
    "Ipswich Town": ("Championship", 2, "VERIFIED_2026_27_OVERRIDE"),
    "Ipswich": ("Championship", 2, "VERIFIED_2026_27_OVERRIDE"),
    # Club Tier 1 / Coppe nazionali reali 2026/27
    "Losanna": ("Super League Svizzera", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Lausanne": ("Super League Svizzera", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Grasshoppers": ("Super League Svizzera", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Inter": ("Serie A", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Genoa": ("Serie A", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Stoccarda": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Stuttgart": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Friburgo": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Freiburg": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Colonia": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Koln": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Borussia Monchengladbach": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Real Betis": ("LaLiga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Betis": ("LaLiga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Arsenal": ("Premier League", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Liverpool": ("Premier League", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Chelsea": ("Premier League", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Manchester City": ("Premier League", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Manchester United": ("Premier League", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Bayern Monaco": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Como": ("Serie A", 1, "VERIFIED_2026_27_OVERRIDE"),
    "AS Roma": ("Serie A", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Roma": ("Serie A", 1, "VERIFIED_2026_27_OVERRIDE"),
    "RB Leipzig": ("Bundesliga", 1, "VERIFIED_2026_27_OVERRIDE"),
    "PSV Eindhoven": ("Eredivisie", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Fenerbahce": ("Super Lig", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Shakhtar Donetsk": ("Ukrainian Premier League", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Bodo Glimt": ("Eliteserien", 1, "VERIFIED_2026_27_OVERRIDE"),
    "TSC Backa Topola": ("SuperLiga Serbia", 1, "VERIFIED_2026_27_OVERRIDE"),
    "Backa Topola": ("SuperLiga Serbia", 1, "VERIFIED_2026_27_OVERRIDE"),
    # Club di seconda divisione / squadre B (fuori perimetro)
    "SG Dynamo Dresden": ("2. Bundesliga", 2, "VERIFIED_2026_27_OVERRIDE"),
    "Dynamo Dresden": ("2. Bundesliga", 2, "VERIFIED_2026_27_OVERRIDE"),
    "Holstein Kiel": ("2. Bundesliga", 2, "VERIFIED_2026_27_OVERRIDE"),
    "SV Darmstadt 98": ("2. Bundesliga", 2, "VERIFIED_2026_27_OVERRIDE"),
    "Darmstadt": ("2. Bundesliga", 2, "VERIFIED_2026_27_OVERRIDE"),
    "CD Extremadura": ("Segunda RFEF", 2, "VERIFIED_2026_27_OVERRIDE"),
    "Paok B": ("Super League 2 Grecia", 2, "VERIFIED_2026_27_OVERRIDE"),
    "OFK Vrsac": ("Prva Liga Serbia", 2, "VERIFIED_2026_27_OVERRIDE"),
    "Ofk Vrsac": ("Prva Liga Serbia", 2, "VERIFIED_2026_27_OVERRIDE"),
}

# Alias locali aggiuntivi (allineati con _KNOWN_TEAM_ALIASES di strict_ticket_pipeline)
_EXTRA_TEAM_ALIASES: Dict[str, str] = {
    "friburgo": "freiburg",
    "borussia m gladbach": "borussia monchengladbach",
    "m gladbach": "borussia monchengladbach",
    "bayern monaco": "bayern munich",
    "as roma": "roma",
    "psv eindhoven": "psv",
    "vfb stuttgart": "stuttgart",
    "1 koln": "koln",
    "real betis": "betis",
    "tsc backa topola": "backa topola",
    "sg dynamo dresden": "dynamo dresden",
    "sv darmstadt 98": "darmstadt",
    "paok b": "paok b",
    "ofk vrsac": "ofk vrsac",
}

_CACHE: Dict[str, Tuple[float, Dict[str, str]]] = {}


def _fold_team_local(name: str) -> str:
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    text = text.casefold()
    text = re.sub(r"['’`]", "", text)
    text = re.sub(r"\b(?:fc|sp|rj|mg|ba|pr|sc|ec|cr|de|do|da)\b", " ", text)
    text = re.sub(r"[^a-z0-9]", " ", text)
    return " ".join(text.split())


def _get_known_aliases() -> Mapping[str, str]:
    try:
        from services.betting.strict_ticket_pipeline import _KNOWN_TEAM_ALIASES
        merged = dict(_KNOWN_TEAM_ALIASES)
    except Exception:
        merged = {}
    merged.update(_EXTRA_TEAM_ALIASES)
    return merged


def normalize_team_canonical(name: str) -> str:
    """Normalizza il nome squadra applicando NFKD fold e `_KNOWN_TEAM_ALIASES`."""
    folded = _fold_team_local(name)
    if not folded:
        return ""
    aliases = _get_known_aliases()
    return aliases.get(folded, folded)


def _infer_tier(league: str) -> int:
    from services.football.context_guards import is_banned_second_division_league

    return 2 if is_banned_second_division_league(league) else 1


class TeamLeagueResolver:
    """
    Gestore della tabella `team_league_2026` in `data/bagent.db`.
    Fornisce la mappa autorevole `team -> lega corrente 2026/27` per validatore e builder.
    """

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)
        self._ensure_schema_and_seed()

    def _ensure_schema_and_seed(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS team_league_2026 (
                    canonical_name TEXT PRIMARY KEY,
                    display_name   TEXT NOT NULL,
                    league         TEXT NOT NULL,
                    tier           INTEGER NOT NULL DEFAULT 1,
                    season         TEXT NOT NULL DEFAULT '2026/27',
                    source         TEXT NOT NULL DEFAULT 'VERIFIED_REGISTRY',
                    last_verified  TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_team_league_2026_league ON team_league_2026(league, tier)"
            )
            conn.commit()

            count = conn.execute("SELECT COUNT(*) FROM team_league_2026").fetchone()[0]
            if count == 0:
                self._sync_from_telemetry_conn(conn)
            self._apply_verified_overrides_conn(conn)
            conn.commit()

    def _sync_from_telemetry_conn(self, conn: sqlite3.Connection) -> int:
        now_str = datetime.now(timezone.utc).isoformat()
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        inserted = 0
        if "team_telemetry_2026" in tables:
            rows = conn.execute(
                "SELECT team_name, normalized_name, league FROM team_telemetry_2026 WHERE league IS NOT NULL AND league != ''"
            ).fetchall()
            for team_name, normalized_name, league in rows:
                display = str(team_name or normalized_name or "").strip()
                if not display:
                    continue
                canonical = normalize_team_canonical(display)
                if not canonical:
                    continue
                tier = _infer_tier(str(league))
                conn.execute(
                    """
                    INSERT INTO team_league_2026 (canonical_name, display_name, league, tier, season, source, last_verified)
                    VALUES (?, ?, ?, ?, '2026/27', 'TELEMETRY_2026', ?)
                    ON CONFLICT(canonical_name) DO UPDATE SET
                        display_name=excluded.display_name,
                        league=excluded.league,
                        tier=excluded.tier,
                        source=excluded.source,
                        last_verified=excluded.last_verified
                    WHERE team_league_2026.source != 'VERIFIED_2026_27_OVERRIDE'
                    """,
                    (canonical, display, str(league).strip(), tier, now_str),
                )
                inserted += 1
        return inserted

    def _apply_verified_overrides_conn(self, conn: sqlite3.Connection) -> None:
        now_str = datetime.now(timezone.utc).isoformat()
        for display_name, (league, tier, source) in VERIFIED_LEAGUE_OVERRIDES_2026.items():
            canonical = normalize_team_canonical(display_name)
            if not canonical:
                continue
            conn.execute(
                """
                INSERT INTO team_league_2026 (canonical_name, display_name, league, tier, season, source, last_verified)
                VALUES (?, ?, ?, ?, '2026/27', ?, ?)
                ON CONFLICT(canonical_name) DO UPDATE SET
                    display_name=excluded.display_name,
                    league=excluded.league,
                    tier=excluded.tier,
                    source=excluded.source,
                    last_verified=excluded.last_verified
                """,
                (canonical, display_name, league, int(tier), source, now_str),
            )

    def sync_from_telemetry(self) -> int:
        """Risincronizza `team_league_2026` da `team_telemetry_2026` preservando gli override verificati."""
        with sqlite3.connect(self.db_path) as conn:
            n = self._sync_from_telemetry_conn(conn)
            self._apply_verified_overrides_conn(conn)
            conn.commit()
        _CACHE.pop(str(self.db_path.resolve()), None)
        return n

    def register_team(
        self,
        team_name: str,
        league: str,
        tier: Optional[int] = None,
        source: str = "VERIFIED_2026_27_OVERRIDE",
    ) -> None:
        canonical = normalize_team_canonical(team_name)
        if not canonical:
            return
        resolved_tier = int(tier) if tier is not None else _infer_tier(league)
        now_str = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO team_league_2026 (canonical_name, display_name, league, tier, season, source, last_verified)
                VALUES (?, ?, ?, ?, '2026/27', ?, ?)
                ON CONFLICT(canonical_name) DO UPDATE SET
                    display_name=excluded.display_name,
                    league=excluded.league,
                    tier=excluded.tier,
                    source=excluded.source,
                    last_verified=excluded.last_verified
                """,
                (canonical, team_name.strip(), league.strip(), resolved_tier, source, now_str),
            )
            conn.commit()
        _CACHE.pop(str(self.db_path.resolve()), None)

    def load_team_league_map(self) -> Dict[str, str]:
        """Restituisce la mappa completa `{team_name / canonical_name -> lega corrente 2026/27}`."""
        mapping: Dict[str, str] = {}
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT canonical_name, display_name, league FROM team_league_2026"
            ).fetchall()
        for canonical, display, league in rows:
            if canonical:
                mapping[canonical] = league
            if display:
                mapping[display] = league
        # Aggiungi gli alias noti che puntano a una canonical presente nella tabella
        for alias_key, target_canonical in _get_known_aliases().items():
            if target_canonical in mapping and alias_key not in mapping:
                mapping[alias_key] = mapping[target_canonical]
        return mapping

    def resolve_team_league(self, team_name: str) -> Optional[str]:
        if not team_name or not team_name.strip():
            return None
        mapping = load_production_team_league_map(self.db_path)
        if team_name in mapping:
            return mapping[team_name]
        canonical = normalize_team_canonical(team_name)
        if canonical in mapping:
            return mapping[canonical]
        folded = _fold_team_local(team_name)
        if folded in mapping:
            return mapping[folded]
        return None

    def resolve_match_leagues(self, match_name: str) -> Tuple[Optional[str], Optional[str]]:
        parts = re.split(r"\s+vs\.?\s+|\s+-\s+", match_name or "", maxsplit=1, flags=re.IGNORECASE)
        if len(parts) != 2:
            return None, None
        return self.resolve_team_league(parts[0].strip()), self.resolve_team_league(parts[1].strip())


def load_production_team_league_map(db_path: Path = DB_PATH) -> Dict[str, str]:
    """
    Carica la mappa di produzione `team -> lega corrente 2026/27` da `team_league_2026`
    con caching basato su mtime del file SQLite.
    """
    resolved = Path(db_path).resolve()
    cache_key = str(resolved)
    mtime = resolved.stat().st_mtime if resolved.exists() else -1.0
    cached = _CACHE.get(cache_key)
    if cached is not None and cached[0] == mtime:
        return dict(cached[1])

    resolver = TeamLeagueResolver(db_path=resolved)
    mapping = resolver.load_team_league_map()
    new_mtime = resolved.stat().st_mtime if resolved.exists() else -1.0
    _CACHE[cache_key] = (new_mtime, dict(mapping))
    return mapping
