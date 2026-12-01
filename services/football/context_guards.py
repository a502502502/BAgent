"""
services/football/context_guards.py — Hard Guard di Integrità Dati, Contesto e Date.

Centralizza tre controlli strutturali usati sia in fase di ingest/analisi che dal validatore:
1. BUG 1 — League Integrity (`LEAGUE_MISMATCH`): confronta la lega dichiarata del match con
   la lega corrente reale di entrambe le squadre (team -> lega).
2. BUG 2 — Sixth Sense Standings Guard (`STANDINGS_FRAMING_MISMATCH`): verifica che ogni
   framing narrativo ("salvezza", "big match", "promozione", punti/delta) sia derivato e
   coerente con standings verificate; senza standings affidabili impone razionale neutro.
3. BUG 5 — Date Cross-Source Verification (`DATE_UNVERIFIED`): verifica che data e ora del
   match siano confermate da una fonte indipendente senza conflitti di giorno o orario.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger("BAgent.ContextGuards")


# ---------------------------------------------------------------------------
# Normalizzazione nomi squadre e competizioni
# ---------------------------------------------------------------------------

def _fold_text(text: str) -> str:
    raw = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    raw = raw.casefold()
    raw = re.sub(r"['’`]", "", raw)
    raw = re.sub(r"[^a-z0-9]+", " ", raw)
    return " ".join(raw.split())


_LEAGUE_CANONICAL_ALIASES: Dict[str, str] = {
    "premier league": "premier league",
    "english premier league": "premier league",
    "england premier league": "premier league",
    "epl": "premier league",
    "championship": "championship",
    "efl championship": "championship",
    "england championship": "championship",
    "english championship": "championship",
    "sky bet championship": "championship",
    "serie a": "serie a",
    "italy serie a": "serie a",
    "italia serie a": "serie a",
    "serie b": "serie b",
    "italy serie b": "serie b",
    "la liga": "la liga",
    "laliga": "la liga",
    "spain la liga": "la liga",
    "primera division": "la liga",
    "bundesliga": "bundesliga",
    "germany bundesliga": "bundesliga",
    "2 bundesliga": "2 bundesliga",
    "ligue 1": "ligue 1",
    "france ligue 1": "ligue 1",
    "ligue 2": "ligue 2",
    "eredivisie": "eredivisie",
    "netherlands eredivisie": "eredivisie",
    "primeira liga": "primeira liga",
    "liga portugal": "primeira liga",
    "jupiler pro league": "jupiler pro league",
    "super lig": "super lig",
    "super league svizzera": "super league svizzera",
    "swiss super league": "super league svizzera",
    "brasileirao": "brasileirao",
    "brasileirao serie a": "brasileirao",
    "liga profesional": "liga profesional",
    "argentina": "liga profesional",
    "argentina liga profesional": "liga profesional",
    "mls": "mls",
    "mls stati uniti": "mls",
    "superliga serbia": "superliga serbia",
    "ukrainian premier league": "ukrainian premier league",
    "eliteserien": "eliteserien",
}

_BANNED_SECOND_DIVISION_KEYWORDS = (
    "championship",
    "serie b",
    "ligue 2",
    "laliga 2",
    "la liga 2",
    "2 bundesliga",
    "league one",
    "league two",
    "eerste divisie",
    "primera nacional",
    "primera b",
    "primera c",
    "primera d",
    "segunda",
    "second division",
    "mls next pro",
    "isthmian",
    "southern league",
    "regionalliga",
    "serie c",
    "serie d",
    "national league",
    "super league 2",
    "prva liga",
    "liga portugal 2",
    "3 liga",
    "lega pro",
)

_CUP_KEYWORDS = (
    "coppa",
    "copa",
    "cup",
    "champions league",
    "europa league",
    "conference league",
    "libertadores",
    "sudamericana",
    "dfb pokal",
    "coupe de france",
    "fa cup",
    "efl cup",
    "carabao",
    "nations league",
    "supercoppa",
    "super cup",
    "taça",
    "taca",
    "pokal",
    "beker",
)


def normalize_league_name(league: Optional[str]) -> str:
    folded = _fold_text(league or "")
    if not folded:
        return ""
    return _LEAGUE_CANONICAL_ALIASES.get(folded, folded)


def is_cup_competition(league: Optional[str]) -> bool:
    folded = _fold_text(league or "")
    return any(kw in folded for kw in _CUP_KEYWORDS)


def is_banned_second_division_league(league: Optional[str]) -> bool:
    """Restituisce True se la lega reale appartiene a una seconda divisione o categoria minore (Regola #56)."""
    folded = _fold_text(league or "")
    if not folded:
        return False
    cleaned = folded.replace("primera division", "primera_division_tier1")
    return any(kw in cleaned for kw in _BANNED_SECOND_DIVISION_KEYWORDS)


def _lookup_team_league(
    team_name: str,
    team_league_map: Optional[Mapping[str, str]],
) -> Optional[str]:
    if not team_league_map or not team_name:
        return None
    if team_name in team_league_map:
        return team_league_map[team_name]

    folded_target = _fold_text(team_name)

    # Prova anche la normalizzazione canonica via _KNOWN_TEAM_ALIASES
    canonical_target = folded_target
    try:
        from services.football.team_league_resolver import normalize_team_canonical
        canonical_target = normalize_team_canonical(team_name) or folded_target
    except Exception:
        pass

    stripped_target = re.sub(
        r"\b(?:fc|afc|sc|cf|ac|as|us|ss|sv|sg|cd|ofk|tsc|city|town|rovers|wanderers|athletic)\b",
        "",
        folded_target,
    )
    stripped_target = " ".join(stripped_target.split())

    exact_map: Dict[str, str] = {}
    stripped_map: Dict[str, str] = {}
    for k, v in team_league_map.items():
        fk = _fold_text(k)
        exact_map[fk] = v
        sk = re.sub(
            r"\b(?:fc|afc|sc|cf|ac|as|us|ss|sv|sg|cd|ofk|tsc|city|town|rovers|wanderers|athletic)\b",
            "",
            fk,
        )
        sk = " ".join(sk.split())
        if sk:
            stripped_map[sk] = v

    if folded_target in exact_map:
        return exact_map[folded_target]
    if canonical_target in exact_map:
        return exact_map[canonical_target]
    if stripped_target and stripped_target in stripped_map:
        return stripped_map[stripped_target]
    return None


def _split_match_teams(match_name: str) -> Tuple[str, str]:
    parts = re.split(r"\s+vs\.?\s+|\s+-\s+", match_name or "", maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return (match_name or "").strip(), ""


# ---------------------------------------------------------------------------
# BUG 1: League Integrity Guard (LEAGUE_MISMATCH) & Perimeter Anti-Contradiction
# ---------------------------------------------------------------------------

def verify_match_league_integrity(
    match_name: str,
    declared_league: Optional[str],
    home_team_league: Optional[str] = None,
    away_team_league: Optional[str] = None,
    team_league_map: Optional[Mapping[str, str]] = None,
    allow_cups: bool = True,
    strict_unknown_teams: bool = False,
) -> Tuple[bool, str]:
    """
    Confronta la competizione dichiarata del match con la lega corrente reale di entrambe le squadre.

    - Guardia anti-contraddizione perimetro: se la lega REALE di una delle due squadre è una
      seconda divisione/categoria bandita (es. Championship) mentre `declared_league` dichiara
      un campionato ammesso (es. Premier League), boccia sempre con `LEAGUE_MISMATCH`.
    - Modalità fail-closed (`strict_unknown_teams=True`): se una squadra non è presente nella
      mappa autorevole e non ha `home_team_league`/`away_team_league`, boccia con `UNVERIFIED_LEAGUE`.
    """
    declared_norm = normalize_league_name(declared_league)
    is_cup = bool(declared_norm and is_cup_competition(declared_norm))

    home, away = _split_match_teams(match_name)
    resolved_home = home_team_league or _lookup_team_league(home, team_league_map)
    resolved_away = away_team_league or _lookup_team_league(away, team_league_map)

    home_norm = normalize_league_name(resolved_home)
    away_norm = normalize_league_name(resolved_away)

    # Fail-closed se strict_unknown_teams=True e mancano dati certificati squadra->lega
    if strict_unknown_teams and not is_cup:
        missing_sides: List[str] = []
        if not home_norm:
            missing_sides.append(home or "Casa")
        if away and not away_norm:
            missing_sides.append(away)
        if missing_sides:
            reason = (
                f"UNVERIFIED_LEAGUE su '{match_name}': squadra/e non presenti nel registro "
                f"certificato team_league_2026 ({', '.join(missing_sides)})."
            )
            logger.warning(reason)
            return False, reason

    # Coppa: consente squadre di campionati diversi, MA verifica che in strict mode non siano squadre ignote
    # o entrambe di seconda divisione/categoria bandita (perimetro Regola #56)
    if allow_cups and is_cup:
        if strict_unknown_teams:
            missing_cup: List[str] = []
            if not home_norm:
                missing_cup.append(home or "Casa")
            if away and not away_norm:
                missing_cup.append(away)
            if missing_cup:
                reason = (
                    f"UNVERIFIED_LEAGUE su '{match_name}' ({declared_league}): squadra/e non censite "
                    f"in team_league_2026 ({', '.join(missing_cup)})."
                )
                logger.warning(reason)
                return False, reason
        if home_norm and away_norm and is_banned_second_division_league(resolved_home) and is_banned_second_division_league(resolved_away):
            reason = (
                f"LEAGUE_MISMATCH (perimetro coppa) su '{match_name}': entrambe le squadre appartengono "
                f"a categorie bandite ({home}: '{resolved_home}', {away}: '{resolved_away}')."
            )
            logger.warning(reason)
            return False, reason
        return True, "OK"

    # Nessuna fonte di lookup disponibile (solo in modalità non-strict)
    if not home_norm and not away_norm:
        return True, "OK"

    mismatches: List[str] = []

    # Guardia anti-contraddizione perimetro (Punto 4): squadra realmente in 2a divisione mascherata da Tier 1
    if home_norm and is_banned_second_division_league(resolved_home) and not is_banned_second_division_league(declared_league):
        mismatches.append(
            f"perimetro violato: {home or 'Casa'} milita realmente in '{resolved_home}' (categoria bandita) "
            f"ma il match è etichettato '{declared_league}'"
        )
    if away_norm and is_banned_second_division_league(resolved_away) and not is_banned_second_division_league(declared_league):
        mismatches.append(
            f"perimetro violato: {away or 'Ospite'} milita realmente in '{resolved_away}' (categoria bandita) "
            f"ma il match è etichettato '{declared_league}'"
        )

    if not declared_norm:
        mismatches.append(
            f"competizione dichiarata mancante (attese squadre: home='{resolved_home}', away='{resolved_away}')"
        )
    else:
        if home_norm and home_norm != declared_norm:
            msg = f"{home or 'Casa'} risulta in '{resolved_home}' ma il match è etichettato '{declared_league}'"
            if msg not in mismatches:
                mismatches.append(msg)
        if away_norm and away_norm != declared_norm:
            msg = f"{away or 'Ospite'} risulta in '{resolved_away}' ma il match è etichettato '{declared_league}'"
            if msg not in mismatches:
                mismatches.append(msg)

    if home_norm and away_norm and home_norm != away_norm:
        mismatches.append(
            f"le due squadre appartengono a leghe diverse ({home}: '{resolved_home}' vs {away}: '{resolved_away}') "
            f"in un match di campionato ('{declared_league}')"
        )

    if mismatches:
        reason = f"LEAGUE_MISMATCH su '{match_name}': " + "; ".join(mismatches) + "."
        logger.warning(reason)
        return False, reason

    return True, "OK"


# ---------------------------------------------------------------------------
# BUG 2: Sixth Sense Narrative & Standings Guard (STANDINGS_FRAMING_MISMATCH)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TeamStanding:
    team: str
    position: int
    points: int
    matches_played: int = 0


@dataclass(frozen=True)
class MatchStandings:
    home: TeamStanding
    away: TeamStanding
    total_teams: int = 20

    @property
    def points_delta(self) -> int:
        return abs(self.home.points - self.away.points)

    def is_bottom_zone(self, pos: int) -> bool:
        # Zona bassa / salvezza: terzo inferiore della classifica (es. >= 14 su 20, >= 16 su 24)
        cutoff = max(1, int(round(self.total_teams * 0.65)))
        return pos >= cutoff

    def is_top_zone(self, pos: int) -> bool:
        # Zona vertice / promozione / alta classifica: top ~35% (es. <= 7 su 20, <= 8 su 24)
        cutoff = max(4, int(round(self.total_teams * 0.35)))
        return pos <= cutoff

    def is_top_half(self, pos: int) -> bool:
        return pos <= max(1, self.total_teams // 2)


def parse_match_standings(raw: Any, match_name: str = "") -> Optional[MatchStandings]:
    """Converte un dict o MatchStandings in MatchStandings verificato, oppure None se incompleto."""
    if raw is None:
        return None
    if isinstance(raw, MatchStandings):
        return raw
    if not isinstance(raw, Mapping):
        return None

    home_name, away_name = _split_match_teams(match_name)
    home_pos = raw.get("home_pos", raw.get("home_position"))
    away_pos = raw.get("away_pos", raw.get("away_position"))
    home_pts = raw.get("home_pts", raw.get("home_points"))
    away_pts = raw.get("away_pts", raw.get("away_points"))
    total_teams = raw.get("total_teams", 20)

    if home_pos is None or away_pos is None or home_pts is None or away_pts is None:
        return None

    try:
        return MatchStandings(
            home=TeamStanding(
                team=str(raw.get("home_team") or home_name or "Casa"),
                position=int(home_pos),
                points=int(home_pts),
                matches_played=int(raw.get("home_played", 0) or 0),
            ),
            away=TeamStanding(
                team=str(raw.get("away_team") or away_name or "Ospite"),
                position=int(away_pos),
                points=int(away_pts),
                matches_played=int(raw.get("away_played", 0) or 0),
            ),
            total_teams=max(4, int(total_teams)),
        )
    except (TypeError, ValueError):
        return None


_RELEGATION_FRAMING_PATTERNS = (
    r"\bsalvezza\b",
    r"\bretrocessione\b",
    r"\bzona\s+rossa\b",
    r"\bbassa\s+classifica\b",
    r"\blotta\s+per\s+non\s+retrocedere\b",
    r"\brelegation\b",
    r"\bplayout\b",
)

_TOP_FRAMING_PATTERNS = (
    r"\bscontro\s+al\s+vertice\b",
    r"\bbig\s+match\b",
    r"\blotta\s+scudetto\b",
    r"\bcorsa\s+scudetto\b",
    r"\bzona\s+promozione\b",
    r"\bcorsa\s+promozione\b",
    r"\balta\s+classifica\b",
    r"\bplayoff\s+promozione\b",
    r"\btitle\s+race\b",
)

_GENERIC_STANDINGS_FRAMING_PATTERNS = (
    r"\bscontro\s+diretto\b",
    r"\bdelta\s*\d+\b",
    r"\ba\s+\d+\s*(?:pt|punti)\b",
)


def _find_patterns(text: str, patterns: Tuple[str, ...]) -> List[str]:
    lowered = (text or "").lower()
    hits: List[str] = []
    for pat in patterns:
        m = re.search(pat, lowered)
        if m:
            hits.append(m.group(0))
    return hits


def audit_sixth_sense_narrative(
    text: str,
    standings: Any = None,
    match_name: str = "",
    require_standings_for_framing: bool = False,
) -> Tuple[bool, str, List[str]]:
    """
    Valida che le affermazioni di contesto del Sesto Senso ("salvezza", "big match", punti)
    siano ancorate e coerenti con standings verificate.
    """
    parsed = parse_match_standings(standings, match_name=match_name)
    relegation_hits = _find_patterns(text, _RELEGATION_FRAMING_PATTERNS)
    top_hits = _find_patterns(text, _TOP_FRAMING_PATTERNS)
    generic_hits = _find_patterns(text, _GENERIC_STANDINGS_FRAMING_PATTERNS)

    violations: List[str] = []

    if parsed is None:
        if require_standings_for_framing and (relegation_hits or top_hits or generic_hits):
            tags = relegation_hits + top_hits + generic_hits
            violations.append(
                f"framing di classifica non verificato ({', '.join(tags)}) in assenza di standings affidabili"
            )
            reason = "STANDINGS_FRAMING_MISMATCH: " + "; ".join(violations)
            logger.warning(reason)
            return False, reason, violations
        return True, "OK", []

    h_pos, a_pos = parsed.home.position, parsed.away.position
    h_pts, a_pts = parsed.home.points, parsed.away.points

    # 1. Verifica framing "salvezza / retrocessione"
    if relegation_hits:
        both_top_half = parsed.is_top_half(h_pos) and parsed.is_top_half(a_pos)
        neither_bottom = (not parsed.is_bottom_zone(h_pos)) and (not parsed.is_bottom_zone(a_pos))
        if both_top_half or neither_bottom:
            violations.append(
                f"tag '{relegation_hits[0]}' contraddice la classifica reale "
                f"({parsed.home.team} {h_pos}° con {h_pts} pt vs {parsed.away.team} {a_pos}° con {a_pts} pt su {parsed.total_teams} squadre)"
            )

    # 2. Verifica framing "big match / vertice / promozione"
    if top_hits:
        neither_top = (not parsed.is_top_zone(h_pos)) and (not parsed.is_top_zone(a_pos))
        both_bottom = parsed.is_bottom_zone(h_pos) and parsed.is_bottom_zone(a_pos)
        if neither_top or both_bottom:
            violations.append(
                f"tag '{top_hits[0]}' contraddice la classifica reale "
                f"({parsed.home.team} {h_pos}° con {h_pts} pt vs {parsed.away.team} {a_pos}° con {a_pts} pt su {parsed.total_teams} squadre)"
            )

    # 3. Verifica riferimenti espliciti a punti ("a 12 pt", "12 punti") e "delta 0"
    lowered = (text or "").lower()
    pts_mentions = re.findall(r"\ba\s+(\d{1,3})\s*(?:pt|punti)\b", lowered)
    for raw_p in pts_mentions:
        claimed_pts = int(raw_p)
        if claimed_pts not in (h_pts, a_pts):
            violations.append(
                f"punteggio citato '{claimed_pts} pt' non coincide con la classifica reale "
                f"({parsed.home.team} {h_pts} pt, {parsed.away.team} {a_pts} pt)"
            )

    delta_mentions = re.findall(r"\bdelta\s*(\d{1,2})\b", lowered)
    for raw_d in delta_mentions:
        claimed_delta = int(raw_d)
        if claimed_delta != parsed.points_delta:
            violations.append(
                f"distacco citato 'Delta {claimed_delta}' non coincide con il delta reale "
                f"({parsed.points_delta} pt: {h_pts} vs {a_pts})"
            )

    if violations:
        reason = "STANDINGS_FRAMING_MISMATCH: " + "; ".join(violations)
        logger.warning(reason)
        return False, reason, violations

    return True, "OK", []


def build_anchored_sixth_sense(
    home: str,
    away: str,
    standings: Any = None,
    factual_note: str = "",
) -> str:
    """
    Genera un razionale Sesto Senso ancorato rigorosamente alle standings verificate.
    Se le standings mancano o sono incomplete, produce SOLO testo neutro e fattuale
    senza alcun tag di classifica ("salvezza", "big match", "promozione", ecc.).
    """
    parsed = parse_match_standings(standings, match_name=f"{home} vs {away}")
    note = (factual_note or "").strip()

    if parsed is None:
        base = (
            f"Analisi neutra/fattuale per {home} vs {away}: standings non verificate, "
            f"valutazione basata esclusivamente su metriche tecniche e telemetria stagionale."
        )
        return f"{base} {note}".strip() if note else base

    h, a = parsed.home, parsed.away
    delta = parsed.points_delta

    if parsed.is_top_zone(h.position) and parsed.is_top_zone(a.position):
        frame = "Scontro di alta classifica / zona vertice"
    elif parsed.is_bottom_zone(h.position) and parsed.is_bottom_zone(a.position):
        frame = "Scontro diretto in zona salvezza"
    elif parsed.is_top_zone(h.position) and parsed.is_bottom_zone(a.position):
        frame = "Testa-coda di classifica"
    elif parsed.is_bottom_zone(h.position) and parsed.is_top_zone(a.position):
        frame = "Sfida tra zona bassa e alta classifica"
    else:
        frame = "Confronto di classifica equilibrato"

    anchored = (
        f"{frame}: {h.team} {h.position}° ({h.points} pt) vs {a.team} {a.position}° ({a.points} pt), "
        f"distacco {delta} pt su {parsed.total_teams} squadre."
    )
    return f"{anchored} {note}".strip() if note else anchored


def sanitize_sixth_sense_summary(
    summary: str,
    home: str,
    away: str,
    standings: Any = None,
    factual_note: str = "",
) -> Tuple[str, bool, List[str]]:
    """
    Valida un testo Sesto Senso (es. generato da LLM o template) contro standings verificate.
    Se contraddice i numeri o introduce framing senza standings, lo sostituisce con un testo
    ancorato ai dati (o neutro/fattuale se standings assenti).

    Restituisce `(testo_finale, modificato, violazioni)`.
    """
    ok, _, violations = audit_sixth_sense_narrative(
        summary,
        standings=standings,
        match_name=f"{home} vs {away}",
        require_standings_for_framing=True,
    )
    if ok:
        return summary, False, []

    safe_text = build_anchored_sixth_sense(home, away, standings=standings, factual_note=factual_note)
    logger.warning(
        "Sixth Sense sanitizzato per %s vs %s (%s)",
        home,
        away,
        "; ".join(violations),
    )
    return safe_text, True, violations


# ---------------------------------------------------------------------------
# BUG 5: Date Cross-Source Verification Hard Gate (DATE_UNVERIFIED)
# ---------------------------------------------------------------------------

def parse_kickoff_datetime(raw: Optional[str]) -> Optional[datetime]:
    """Estrae una datetime naive (YYYY-MM-DD HH:MM) dai formati kickoff usati da BAgent."""
    if not raw or not str(raw).strip():
        return None
    text = str(raw).strip()

    # Formato compatto Netwin: YYYYMMDD HH:MM[:SS]
    m_compact = re.match(r"^(\d{4})(\d{2})(\d{2})[ T](\d{2}):(\d{2})", text)
    if m_compact:
        try:
            return datetime(
                int(m_compact.group(1)),
                int(m_compact.group(2)),
                int(m_compact.group(3)),
                int(m_compact.group(4)),
                int(m_compact.group(5)),
            )
        except ValueError:
            return None

    # Formato ISO: YYYY-MM-DD[T ]HH:MM
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{1,2}):(\d{2})", text)
    if m_iso:
        try:
            return datetime(
                int(m_iso.group(1)),
                int(m_iso.group(2)),
                int(m_iso.group(3)),
                int(m_iso.group(4)),
                int(m_iso.group(5)),
            )
        except ValueError:
            return None

    # Formato italiano: DD/MM/YYYY [ore ]HH:MM
    m_it = re.search(r"(\d{2})/(\d{2})/(\d{4})(?:\s+ore)?\s+(\d{1,2}):(\d{2})", text, flags=re.IGNORECASE)
    if m_it:
        try:
            return datetime(
                int(m_it.group(3)),
                int(m_it.group(2)),
                int(m_it.group(1)),
                int(m_it.group(4)),
                int(m_it.group(5)),
            )
        except ValueError:
            return None

    return None


def verify_kickoff_cross_source(
    match_name: str,
    primary_kickoff: Optional[str],
    secondary_kickoff: Optional[str] = None,
    max_delta_minutes: int = 90,
    require_independent_confirmation: bool = True,
) -> Tuple[bool, str]:
    """
    Hard gate di verifica data/ora del match tra fonte primaria e fonte indipendente.

    - Se `primary_kickoff` non è parsabile -> `DATE_UNVERIFIED`.
    - Se `secondary_kickoff` è assente e `require_independent_confirmation=True` -> `DATE_UNVERIFIED`.
    - Se `secondary_kickoff` è presente ma la data calendario differisce (es. 1 dic vs 2 dic)
      o lo scarto supera `max_delta_minutes` -> `DATE_UNVERIFIED`.
    """
    dt_primary = parse_kickoff_datetime(primary_kickoff)
    if dt_primary is None:
        reason = f"DATE_UNVERIFIED su '{match_name}': data/ora primaria non valida o incompleta ('{primary_kickoff}')."
        logger.warning(reason)
        return False, reason

    if not secondary_kickoff or not str(secondary_kickoff).strip():
        if require_independent_confirmation:
            reason = (
                f"DATE_UNVERIFIED su '{match_name}': data/ora '{primary_kickoff}' priva di conferma "
                f"da fonte indipendente."
            )
            logger.warning(reason)
            return False, reason
        return True, "OK"

    dt_secondary = parse_kickoff_datetime(secondary_kickoff)
    if dt_secondary is None:
        reason = (
            f"DATE_UNVERIFIED su '{match_name}': data/ora fonte indipendente non valida ('{secondary_kickoff}')."
        )
        logger.warning(reason)
        return False, reason

    if dt_primary.date() != dt_secondary.date():
        reason = (
            f"DATE_UNVERIFIED su '{match_name}': conflitto data tra fonti "
            f"(primaria '{primary_kickoff}' vs secondaria '{secondary_kickoff}')."
        )
        logger.warning(reason)
        return False, reason

    delta_minutes = abs((dt_primary - dt_secondary).total_seconds()) / 60.0
    if delta_minutes > max_delta_minutes:
        reason = (
            f"DATE_UNVERIFIED su '{match_name}': conflitto orario tra fonti "
            f"({delta_minutes:.0f} min di scarto: '{primary_kickoff}' vs '{secondary_kickoff}')."
        )
        logger.warning(reason)
        return False, reason

    return True, "OK"
