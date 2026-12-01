#!/usr/bin/env python3
"""
services/betting/strict_ticket_pipeline.py
Pipeline Sequenziale Rigorosa & Calcolo Matematico Pre-Costruzione Schedine (Regole #37, #38, #39, #40, #41, #42, #43).

Nessun ticket o selezione può essere proposto se non supera TUTTI gli 8 Stadi in ordine sequenziale:
Fase 1: Verifica Roster 2026/27 (DB Locale + API Transfers — Anti-Allucinazione)
Fase 2: Verifica Infortuni & Squalifiche (API /injuries — Anti-Indisponibili)
Fase 3: Verifica Distinte Ufficiali Titolari (API /fixtures/lineups — Anti-Panchina)
Fase 4: Audit di Sesto Senso & Contesto Tattico (OBBLIGATORIO: rassegna stampa, motivazione, spogliatoio, trappole)
Fase 5: Calcolo Probabilità Reale Coniugata & Tempi (Poisson Bivariata ponderata da Sesto Senso)
Fase 6: Edge Matematico Reale (informativo: Edge = P_real * Quota - 1; sotto +4% = WARNING, mai bocciatura)
Fase 7: Filtro Strutturale di Mercato (Mercati 1° Tempo pienamente ammessi da quota >= 1.20 via Poisson)
Fase 8: Staking Scientifico & Money Management (Kelly Frazionario: Max 5-8% cassa per ticket)
"""

from __future__ import annotations
import math
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Any, Tuple, Optional
from pathlib import Path

from services.analysis.xg_poisson_engine import QuantitativeEngine
from services.football.squad_absence_checker import SquadAbsenceChecker, PlayerAuditReport
from services.betting.kelly_staking_engine import KellyStakingEngine
from services.betting.netwin_odds_checker import NetwinOddsChecker
from services.football.sixth_sense.lambda_context import (
    context_from_signals,
    events_from_mappings,
    project_attack,
)
from services.football.sixth_sense.calibration import (
    MIN_PLAYED_BEFORE,
    SeasonMatch,
    load_factors,
    load_finished_matches,
    played_before,
    season_key,
)
from config.settings import (
    CERTIFICATION_MIN_EDGE,
    STAR_EDGE_THRESHOLD,
    NEGATIVE_EDGE_CUTOFF,
)
from services.football.context_guards import (
    _lookup_team_league,
    _split_match_teams,
    audit_sixth_sense_narrative,
    is_banned_second_division_league,
    verify_kickoff_cross_source,
    verify_match_league_integrity,
)
from services.football.team_league_resolver import load_production_team_league_map

@dataclass
class MarketCandidate:
    match_name: str
    tournament: str
    market_name: str
    bookmaker_odd: float
    fixture_id: Optional[int] = None
    player_name: Optional[str] = None
    team_name: Optional[str] = None
    sixth_sense_analysis: str = ""        # Analisi tattica, rassegna stampa, motivazioni, clima spogliatoio
    sixth_sense_risk_flags: List[str] = field(default_factory=list) # es. "ROTATION_RISK", "SLOW_START", "LOW_MOTIVATION"
    sixth_sense_events: List[dict] = field(default_factory=list)  # eventi strutturati: team, event_type, impact, confidence
    estimated_p_1h: float = 0.50          # Probabilità evento nel 1°T (0.0 - 1.0)
    estimated_p_2h: float = 0.60          # Probabilità evento nel 2°T (0.0 - 1.0)
    estimated_p_90: Optional[float] = None # Ignorata dal gate: la P reale esce dal motore
    xg_home: Optional[float] = None
    xg_away: Optional[float] = None
    avg_corners_home: Optional[float] = None
    avg_corners_away: Optional[float] = None
    is_compound_time_market: bool = False  # Richiede evento in entrambi i tempi? (es. Segna Entrambi Tempi)
    is_intermediate_deadline: bool = False # Può morire al 45' cancellando il 2°T? (es. HT/FT, Gol Entrambi Tempi)
    market_type: str = ""                  # '1X2', 'CORNER', 'FIRST_HALF', 'GOALS', 'COMBO', 'CARDS'
    team_avg_shots: Optional[float] = None # Regola #45: media tiri totali squadra a partita
    team_avg_shots_on_target: Optional[float] = None # Regola #45: media tiri in porta
    has_upcoming_midweek_cup: bool = False # Rischio turnover/coppe europee infrasettimanali
    is_first_half_only: bool = False       # Mercato che si conclude al 45'
    verified_standings_delta: Optional[int] = None # Regola #55: Differenza punti reale tra le due squadre
    verified_sources_checked: bool = True  # Regola #55: Obbligo di consultazione diretta fonti reali
    verified_source_notes: str = ""        # Regola #55: Fonti reali consultate (FootyStats / Sofascore)
    netwin_actual_odd: Optional[float] = None # Pilastro 1: Quota reale rilevata su Netwin.it
    pre_match_odd_favorite: Optional[float] = None # Quota 1X2 pre-match della favorita
    is_parachute_market: bool = False      # Regola #66: Mercato inteso come paracadute/copertura difensiva
    kickoff_time: Optional[str] = None     # Data e ora del match (es. '2026-09-24 20:45 CEST')
    home_matches_played: Optional[int] = None  # Usato solo se la fonte esterna non ha la squadra
    away_matches_played: Optional[int] = None
    flashscore_match_id: Optional[str] = None  # Regola #88: ID match Flashscore per verifica formazione ufficiale (df_li_1_)
    official_starter_verified: bool = False    # Regola #88: True SOLO se la distinta ufficiale è uscita e il giocatore è nei 22 titolari
    # Guardie integrità dati, contesto e date (BUG 1, BUG 2, BUG 5)
    team_leagues: Optional[Tuple[Optional[str], Optional[str]]] = None  # Lega reale (casa, ospite) per check LEAGUE_MISMATCH
    standings: Optional[Any] = None            # Classifica verificata (MatchStandings o dict) per audit Sesto Senso
    require_verified_standings_framing: bool = False  # Se True blocca framing di classifica senza standings
    secondary_kickoff_time: Optional[str] = None      # Data/ora da fonte indipendente per hard gate DATE_UNVERIFIED
    date_verified: Optional[bool] = None              # Esito esplicito verifica data cross-source (False -> hard block)



@dataclass
class ValidationReport:
    passed: bool
    candidate: MarketCandidate
    stage_failed: Optional[int] = None
    rejection_reason: Optional[str] = None
    real_probability: float = 0.0
    fair_odds: float = 0.0
    mathematical_edge: float = 0.0
    details: str = ""
    sixth_sense_summary: str = ""
    edge_warning: Optional[str] = None
    verdict: str = ""                 # 'STELLA' | 'OCCHIO' | 'CROCE' | 'BOCCIATO'
    certification_label: str = ""     # 'CERTIFICATO VALUE (TIER-1)' | 'LOW-RISK / NO-EDGE' | 'ESCLUSO (EDGE NEGATIVO)' | 'BOCCIATO'


@dataclass
class TicketValidationReport:
    passed: bool
    num_selections: int
    total_odds: float
    recommended_stake: float
    stake_percentage: float
    legs_reports: List[ValidationReport]
    rejection_reasons: List[str]
    cloud_audit: Optional[Dict[str, Any]] = None
    potential_win: float = 0.0
    valid_selections: int = 0
    excluded_legs: List[ValidationReport] = field(default_factory=list)
    certification_label: str = ""


def _match_sides(match_name: str) -> Optional[Tuple[str, str]]:
    parts = match_name.split(" vs ")
    if len(parts) != 2:
        return None
    home, away = parts[0].strip(), parts[1].strip()
    if not home or not away:
        return None
    return home, away


def _season_block(candidate: MarketCandidate, reason: str) -> ValidationReport:
    return ValidationReport(
        passed=False,
        candidate=candidate,
        stage_failed=0,
        rejection_reason=f"[BLOCCATO - PARTENZA DOPO 3 PARTITE] {candidate.match_name}. {reason}",
        details=reason,
    )


def _season_of(candidate: MarketCandidate) -> str:
    kickoff = (candidate.kickoff_time or "").strip()[:10]
    try:
        return season_key(date.fromisoformat(kickoff))
    except ValueError:
        return season_key(date.today())


def normalize_kickoff(raw: str) -> str:
    """`20261003 19:45:00` diventa `2026-10-03 19:45`. Il formato già ISO resta com'è."""
    text = (raw or "").strip()
    matched = re.match(r"^(\d{4})(\d{2})(\d{2})(?:[ T](\d{2}):(\d{2}))?", text)
    if not matched:
        return text
    day = f"{matched.group(1)}-{matched.group(2)}-{matched.group(3)}"
    if matched.group(4):
        return f"{day} {matched.group(4)}:{matched.group(5)}"
    return day


def _fold_team(name: str) -> str:
    import unicodedata

    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    text = text.casefold()
    text = re.sub(r"['’]", "", text)
    text = re.sub(r"\b(?:fc|sp|rj|mg|ba|pr|sc|ec|cr|de|do|da)\b", " ", text)
    text = re.sub(r"[^a-z0-9]", " ", text)
    return " ".join(text.split())


_KNOWN_TEAM_ALIASES: dict[str, str] = {
    # Argentina (Netwin -> DB / FootyStats canonical)
    "instituto cordoba": "instituto",
    "talleres de cordoba": "talleres cordoba",
    "talleres cordoba": "talleres cordoba",
    "gimnasia y esgrima mendoza": "gimnasia mendoza",
    "gimnasia esgrima mendoza": "gimnasia mendoza",
    "sarmiento junin": "sarmiento",
    "newells old boys": "newells old boys",
    "central cordoba": "central cordoba sde",
    "racing": "racing club",
    "racing club": "racing club",
    # Brasile
    "atletico mineiro": "atletico",
    "atletico mg": "atletico",
    "vasco gama": "vasco",
    "paranaense": "athletico",
    "atletico paranaense": "athletico",
    "atletico pr": "athletico",
    "athletico pr": "athletico",
    "athletico paranaense": "athletico",
    "bragantino": "bragantino",
    "red bull bragantino": "bragantino",
    # Europa Tier 1 (Netwin IT -> FootyStats / Football-Data canonical)
    "lilla": "lille",
    "nizza": "nice",
    "sporting": "sporting cp",
    "sporting lisbona": "sporting cp",
    "konyaspor club": "konyaspor",
    "psg": "psg",
    "paris saint germain": "psg",
    "coventry city": "coventry",
    "ipswich town": "ipswich",
    "leeds united": "leeds",
    "newcastle united": "newcastle",
    "hull city": "hull",
    "barcellona": "barcelona",
    "siviglia": "sevilla",
    "espanyol": "espanol",
    "rayo vallecano": "vallecano",
    "racing santander": "santander",
    "deportivo la coruna": "la coruna",
    "cf malaga": "malaga",
    "lipsia": "rb leipzig",
    "eintracht francoforte": "eintracht frankfurt",
    "stoccarda": "stuttgart",
    "colonia": "koln",
    "excelsior rotterdam": "excelsior",
    "losanna": "lausanne",
    "steaua bucarest": "fcsb",
    "afk csikszereda miercurea ciuc": "csikszereda m ciuc",
    "petrolul ploiesti": "petrolul",
    "sepsi osk sfantu gheorghe": "sepsi sf gheorghe",
    "copenaghen": "copenhagen",
    # UEFA Nations League (Italian Netwin -> FootyStats English canonical)
    "germania": "germany",
    "grecia": "greece",
    "olanda": "netherlands",
    "danimarca": "denmark",
    "portogallo": "portugal",
    "irlanda": "republic of ireland",
    "repubblica d irlanda": "republic of ireland",
    "galles": "wales",
    "norvegia": "norway",
    "azerbaigian": "azerbaijan",
    "gibilterra": "gibraltar",
    "israele": "israel",
    "belgio": "belgium",
    "francia": "france",
    "spagna": "spain",
    "inghilterra": "england",
    "repubblica ceca": "czech republic",
    "croazia": "croatia",
    "turchia": "turkey",
    "svezia": "sweden",
    "polonia": "poland",
    "bosnia erzegovina": "bosnia and herzegovina",
    "ungheria": "hungary",
    "irlanda del nord": "northern ireland",
    "isole far oer": "faroe islands",
    "slovacchia": "slovakia",
    "svizzera": "switzerland",
    "finlandia": "finland",
    "islanda": "iceland",
    "cipro": "cyprus",
    "bielorussia": "belarus",
    "liechtenstein": "liechtenstein",
    "malta": "malta",
    "kosovo": "kosovo",
    "serbia": "serbia",
    "austria": "austria",
}

_DB_LEAGUES = {
    "argentina": {"primera division arg"},
    "primera": {"primera division arg"},
    "brasile": {"brazil serie a"},
    "brazil": {"brazil serie a"},
    "brasileirao": {"brazil serie a"},
    "nations league": {"uefa nations league"},
    "uefa nations league": {"uefa nations league"},
}


def _db_leagues(tournament: str) -> set[str]:
    key = (tournament or "").casefold()
    names: set[str] = set()
    for token, leagues in _DB_LEAGUES.items():
        if token in key:
            names |= leagues
    return names


def _resolve_season_team(matches: List[SeasonMatch], label: str, leagues: set[str]) -> Optional[str]:
    """Allinea 'Atletico Tucuman' o 'Instituto Cordoba' al nome presente nello storico, dentro la lega giusta."""
    target = _fold_team(label)
    if len(target) < 4:
        return None
    target_alias = _KNOWN_TEAM_ALIASES.get(target, target)
    for match in matches:
        if leagues and match.league.casefold() not in leagues:
            continue
        for side in (match.home_team, match.away_team):
            folded = _fold_team(side)
            if len(folded) < 4:
                continue
            folded_alias = _KNOWN_TEAM_ALIASES.get(folded, folded)
            if (
                folded == target
                or folded == target_alias
                or folded_alias == target
                or folded_alias == target_alias
                or target in folded
                or folded in target
                or target_alias in folded
                or folded in target_alias
            ):
                return side
    return None


class StrictTicketPipeline:
    """
    Pipeline di validazione a 8 stadi con Sesto Senso integrato obbligatorio.
    """

    MIN_EDGE_THRESHOLD = CERTIFICATION_MIN_EDGE  # Soglia configurabile da config/settings.py (default +4.0%)
    STAR_EDGE_THRESHOLD = STAR_EDGE_THRESHOLD
    NEGATIVE_EDGE_CUTOFF = NEGATIVE_EDGE_CUTOFF
    MIN_LEG_PROBABILITY_THRESHOLD = 0.72 # Minimo 72.0% di probabilità per singola gamba di multipla
    MAX_SESSION_BANKROLL_PCT = 0.15 # Max 15% del capitale totale investito in una sessione
    MAX_TICKET_BANKROLL_PCT = 0.08  # Max 8% del capitale su singolo ticket

    def __init__(
        self,
        checker: Optional[SquadAbsenceChecker] = None,
        netwin_checker: Optional[NetwinOddsChecker] = None,
        engine: Optional[QuantitativeEngine] = None,
        season_matches: Optional[List[SeasonMatch]] = None,
        min_certification_edge: Optional[float] = None,
        team_league_map: Optional[Dict[str, str]] = None,
        require_verified_date: Optional[bool] = None,
        strict_certification_mode: bool = False,
    ):
        self.checker = checker or SquadAbsenceChecker()
        self.netwin_checker = netwin_checker or NetwinOddsChecker()
        self.engine = engine or QuantitativeEngine()
        self.season_matches = season_matches
        self.min_certification_edge = (
            float(min_certification_edge)
            if min_certification_edge is not None
            else float(self.MIN_EDGE_THRESHOLD)
        )
        self.strict_certification_mode = bool(strict_certification_mode)
        if team_league_map is None:
            try:
                self.team_league_map = load_production_team_league_map()
            except Exception:
                self.team_league_map = {}
        else:
            self.team_league_map = dict(team_league_map)
        if require_verified_date is None:
            self.require_verified_date = self.strict_certification_mode
        else:
            self.require_verified_date = bool(require_verified_date)

    @classmethod
    def for_certification(
        cls,
        *,
        min_certification_edge: Optional[float] = None,
        team_league_map: Optional[Dict[str, str]] = None,
        require_verified_date: bool = True,
        **kwargs: Any,
    ) -> "StrictTicketPipeline":
        """
        Costruttore fail-closed per la pipeline di certificazione pre-emissione (Regola #75/#76):
        - `strict_certification_mode=True` (input mancanti = BOCCIATO UNVERIFIED_*)
        - `require_verified_date=True` di default
        - `team_league_map` caricata automaticamente da `team_league_2026` in `data/bagent.db`
        """
        return cls(
            min_certification_edge=min_certification_edge,
            team_league_map=team_league_map,
            require_verified_date=require_verified_date,
            strict_certification_mode=True,
            **kwargs,
        )

    def classify_edge(self, edge: float) -> Tuple[str, str]:
        """
        Determina dinamicamente `(verdict, certification_label)` dall'edge reale calcolato (BUG 4):
        - edge < 0.0                          -> ('CROCE', 'ESCLUSO (EDGE NEGATIVO)')
        - 0.0 <= edge < min_certification_edge -> ('OCCHIO', 'LOW-RISK / NO-EDGE')
        - min_certification_edge <= edge < 5% -> ('OCCHIO', 'CERTIFICATO VALUE (TIER-1)')
        - edge >= 5%                          -> ('STELLA', 'CERTIFICATO VALUE (TIER-1)')
        """
        if edge < self.NEGATIVE_EDGE_CUTOFF:
            return "CROCE", "ESCLUSO (EDGE NEGATIVO)"
        verdict = "STELLA" if edge >= self.STAR_EDGE_THRESHOLD else "OCCHIO"
        if edge < self.min_certification_edge:
            return verdict, "LOW-RISK / NO-EDGE"
        return verdict, "CERTIFICATO VALUE (TIER-1)"

    @staticmethod
    def calculate_poisson(lmbda: float, k: int) -> float:
        if lmbda <= 0:
            return 1.0 if k == 0 else 0.0
        return (math.exp(-lmbda) * (lmbda ** k)) / math.factorial(k)

    def _goal_lambdas(self, candidate: MarketCandidate):
        """xG di partenza scalati dagli eventi e dalle bandiere. I valori sul candidato restano grezzi."""
        if candidate.xg_home is None or candidate.xg_away is None:
            return None
        context = context_from_signals(
            candidate.sixth_sense_risk_flags,
            events_from_mappings(candidate.sixth_sense_events),
            candidate.xg_home,
            candidate.xg_away,
        )
        return project_attack(
            candidate.xg_home,
            candidate.xg_away,
            context,
            load_factors(_season_of(candidate)),
        )

    def _probability_from_model(self, candidate: MarketCandidate) -> Optional[float]:
        """P reale dal Poisson gol/tiri/cartellini/parate o dalla binomiale negativa dei corner. Mai da estimated_p_90."""
        name = candidate.market_name.lower()
        m_type = (candidate.market_type or "").upper()

        # 1. Mercati Corner (totali o di squadra)
        if "corner" in name or "angoli" in name or m_type == "CORNER":
            # Corner di squadra
            team_corner_match = re.search(r"over\s*(\d+(?:\.\d+)?)", name)
            if team_corner_match and any(w in name for w in ["squadra", "ospite", "away", "casa", "home", "manchester", "man utd"]):
                line = float(team_corner_match.group(1))
                is_away = any(w in name for w in ["ospite", "away", "squadra 2", "manchester", "man utd"])
                lmbda = candidate.avg_corners_away if is_away else candidate.avg_corners_home
                if lmbda is None:
                    lmbda = candidate.avg_corners_away or candidate.avg_corners_home
                if lmbda is not None and lmbda > 0:
                    k_max = int(math.floor(line))
                    return max(0.01, min(0.99, 1.0 - sum(self.calculate_poisson(lmbda, k) for k in range(k_max + 1))))

            # Corner totali
            if candidate.avg_corners_home is not None and candidate.avg_corners_away is not None:
                p_c = self.engine.corner_market_probability(
                    candidate.avg_corners_home,
                    candidate.avg_corners_away,
                    candidate.market_name,
                )
                if p_c is not None:
                    return p_c

        # 2. Mercati Tiri Totali Squadra (Volume Balistico Telemetrico)
        if "tiri" in name or m_type == "SHOTS":
            shots_match = re.search(r"over\s*(\d+(?:\.\d+)?)", name)
            if shots_match and candidate.team_avg_shots is not None and candidate.team_avg_shots > 0:
                line = float(shots_match.group(1))
                k_max = int(math.floor(line))
                return max(0.01, min(0.99, 1.0 - sum(self.calculate_poisson(candidate.team_avg_shots, k) for k in range(k_max + 1))))

        # 3. Mercati Cartellini Totali (Volume Disciplinare)
        if "cartellin" in name or m_type == "CARDS":
            cards_match = re.search(r"over\s*(\d+(?:\.\d+)?)", name)
            if cards_match:
                line = float(cards_match.group(1))
                # Lambda attesa cartellini calibrata su top campionati (default 4.80)
                lmbda_cards = 4.80
                k_max = int(math.floor(line))
                return max(0.01, min(0.99, 1.0 - sum(self.calculate_poisson(lmbda_cards, k) for k in range(k_max + 1))))

        # 4. Mercati Parate Portiere
        if "parate" in name or m_type == "SAVES":
            saves_match = re.search(r"over\s*(\d+(?:\.\d+)?)", name)
            if saves_match:
                line = float(saves_match.group(1))
                # Media parate portiere contro avversari offensivi (default 3.20)
                lmbda_saves = 3.20
                k_max = int(math.floor(line))
                return max(0.01, min(0.99, 1.0 - sum(self.calculate_poisson(lmbda_saves, k) for k in range(k_max + 1))))

        # 5. Mercati Gol Tradizionali / Combo / Tempi via Dixon-Coles
        attack = self._goal_lambdas(candidate)
        if attack is None:
            return None
        return self.engine.goal_market_probability(
            attack.xg_home,
            attack.xg_away,
            candidate.market_name,
        )

    def calculate_joint_probability(self, candidate: MarketCandidate) -> Tuple[Optional[float], float, str]:
        """
        Probabilità, fair odd ed edge dal motore quantitativo.
        Ritorna p=None se mancano xG/corner o se il mercato non è mappato.
        """
        p_full = self._probability_from_model(candidate)
        if p_full is None:
            return None, 0.0, (
                "Probabilità non calcolata: servono xg_home e xg_away "
                "(oppure medie corner per i mercati corner) e un mercato mappato sul motore."
            )

        fair_odd = 1.0 / max(0.001, p_full)
        implied_prob = 1.0 / candidate.bookmaker_odd
        edge = (p_full * candidate.bookmaker_odd) - 1.0
        attack = self._goal_lambdas(candidate)
        sense = ""
        if attack is not None and attack.notes:
            sense = (
                f" Sesto senso: xG {attack.base_home:.2f}/{attack.base_away:.2f}"
                f" → {attack.xg_home:.2f}/{attack.xg_away:.2f}"
                f" ({'; '.join(attack.notes)})."
            )
        report = (
            f"Motore Dixon-Coles: P(Reale)={p_full*100:.1f}% (Fair Odd: @{fair_odd:.2f}). "
            f"Quota bookmaker @{candidate.bookmaker_odd:.2f} richiede {implied_prob*100:.1f}%. "
            f"Edge Matematico: {edge*100:+.1f}%.{sense}"
        )
        return p_full, edge, report

    def ticket_joint_probability(self, candidates: List[MarketCandidate]) -> Optional[float]:
        """
        Probabilità del ticket. Partite diverse si moltiplicano.
        Due mercati sulla stessa partita si intersecano sulla matrice dei punteggi:
        il prodotto delle marginali vale solo se gli eventi sono indipendenti.
        """
        if not candidates:
            return None
        groups: Dict[tuple, List[MarketCandidate]] = {}
        for candidate in candidates:
            if candidate.fixture_id is not None:
                key = ("fixture", candidate.fixture_id)
            else:
                key = ("name", " ".join(candidate.match_name.lower().split()))
            groups.setdefault(key, []).append(candidate)

        joint = 1.0
        for group in groups.values():
            if len(group) == 1:
                probability = self._probability_from_model(group[0])
                if probability is None:
                    return None
                joint *= probability
                continue
            if any("corner" in candidate.market_name.lower() for candidate in group):
                return None
            attacks = [self._goal_lambdas(candidate) for candidate in group]
            if any(attack is None for attack in attacks):
                return None
            xg_pairs = {(attack.xg_home, attack.xg_away) for attack in attacks}
            if len(xg_pairs) != 1:
                return None
            xg_home, xg_away = next(iter(xg_pairs))
            probability = self.engine.joint_goal_probability(
                xg_home,
                xg_away,
                [candidate.market_name for candidate in group],
            )
            if probability is None:
                return None
            joint *= probability
        return joint

    def _early_sample_warning(self, candidate: MarketCandidate) -> str | ValidationReport | None:
        """Meno di 3 partite chiuse è un avviso. L'xG con shrinkage resta utilizzabile."""
        sides = _match_sides(candidate.match_name)
        if sides is None:
            return _season_block(
                candidate,
                "Manca il formato 'Squadra vs Squadra': non posso contare le partite già giocate.",
            )
        home, away = sides
        kickoff = (candidate.kickoff_time or "").strip()[:10] or date.today().isoformat()
        loaded = self.season_matches
        if loaded is None:
            loaded = load_finished_matches(_season_of(candidate))
        home_played = away_played = None
        if loaded:
            home_played = played_before(loaded, home, kickoff, candidate.tournament)
            away_played = played_before(loaded, away, kickoff, candidate.tournament)
            leagues = _db_leagues(candidate.tournament)
            if leagues and (home_played is None or away_played is None):
                if home_played is None:
                    resolved = _resolve_season_team(loaded, home, leagues)
                    if resolved:
                        home_played = played_before(loaded, resolved, kickoff, "")
                if away_played is None:
                    resolved = _resolve_season_team(loaded, away, leagues)
                    if resolved:
                        away_played = played_before(loaded, resolved, kickoff, "")
        if home_played is None:
            home_played = candidate.home_matches_played
        if away_played is None:
            away_played = candidate.away_matches_played
        if home_played is None or away_played is None:
            if candidate.xg_home is not None and candidate.xg_away is not None:
                return (
                    "[AVVISO CAMPIONE CORTO] Storico partite locali non registrato nel DB per una o entrambe le squadre: "
                    "valutazione condotta su telemetria oggettiva xG e shrinkage."
                )
            return _season_block(
                candidate,
                "Storico del campionato in corso non caricato: senza le partite già giocate la selezione non parte.",
            )
        short = []
        if home_played < MIN_PLAYED_BEFORE:
            short.append(f"{home} ne ha {home_played}")
        if away_played < MIN_PLAYED_BEFORE:
            short.append(f"{away} ne ha {away_played}")
        if short:
            return (
                "[AVVISO CAMPIONE CORTO] Meno di 3 partite chiuse. "
                + "; ".join(short)
                + ". L'xG resta quello shrunk sulla media di lega."
            )
        return None

    def validate_candidate(self, candidate: MarketCandidate) -> ValidationReport:
        """
        Applica il funnel sequenziale degli Stadi Obbligatori con Hard Gates.
        """
        # =====================================================================
        # GATE 0.05: ANTI-TIME-TRAVEL & CONTROLLO VALIDITÀ TEMPORALE (Regola #76)
        # =====================================================================
        # Regola #76: se presente, deve contenere data e orario d'inizio completi e non anacronistici
        if candidate.kickoff_time:
            candidate.kickoff_time = normalize_kickoff(candidate.kickoff_time)
        if candidate.kickoff_time:
            time_str = candidate.kickoff_time.strip().upper()
            if any(past in time_str for past in ["2024", "2025", "2023", "2022"]):
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - GATE 0.05: DATA NON ATTUALE / PARTITA VECCHIA] {candidate.match_name} "
                        f"ha data '{candidate.kickoff_time}', relativa a una stagione passata. "
                        f"Tassativamente vietato scommettere su match archiviati o anacronistici!"
                    ),
                    details=f"Data evento '{candidate.kickoff_time}' antecedente alla stagione operativa corrente."
                )
            # Verifica presenza dell'orario (es. 'HH:MM')
            has_time = bool(re.search(r"\b\d{1,2}:\d{2}\b", candidate.kickoff_time))
            if not has_time:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #76: ORA MANCANTE] {candidate.match_name} "
                        f"ha kickoff_time '{candidate.kickoff_time}', ma manca l'orario di inizio (richiesto es. 'HH:MM'). "
                        f"La Regola #76 impone che data e ora siano sempre presenti."
                    ),
                    details=f"kickoff_time privo di orario: '{candidate.kickoff_time}'",
                    verdict="BOCCIATO",
                    certification_label="BOCCIATO",
                )

        # =====================================================================
        # GATE 0.25 + GATE 0.05: INTEGRITÀ COMPETIZIONE (LEAGUE_MISMATCH / UNVERIFIED_LEAGUE)
        #                         E VERIFICA DATA CROSS-SOURCE (DATE_UNVERIFIED / UNVERIFIED_DATE)
        # Valutati congiuntamente per non mascherare un LEAGUE_MISMATCH dietro un DATE_UNVERIFIED.
        # =====================================================================
        gate0_integrity_errors: List[str] = []

        home_team_league = candidate.team_leagues[0] if candidate.team_leagues and len(candidate.team_leagues) >= 1 else None
        away_team_league = candidate.team_leagues[1] if candidate.team_leagues and len(candidate.team_leagues) >= 2 else None
        declared_already_banned = is_banned_second_division_league(candidate.tournament)
        if not declared_already_banned and (home_team_league or away_team_league or self.team_league_map or self.strict_certification_mode):
            league_ok, league_reason = verify_match_league_integrity(
                match_name=candidate.match_name,
                declared_league=candidate.tournament,
                home_team_league=home_team_league,
                away_team_league=away_team_league,
                team_league_map=self.team_league_map,
                strict_unknown_teams=self.strict_certification_mode,
            )
            if not league_ok:
                tag = "UNVERIFIED_LEAGUE" if "UNVERIFIED_LEAGUE" in league_reason else "LEAGUE_MISMATCH"
                gate0_integrity_errors.append(f"[BLOCCATO - GATE 0.25: {tag}] {league_reason}")

        # BUG 5: Date verification hard gate (DATE_UNVERIFIED / UNVERIFIED_DATE)
        if candidate.secondary_kickoff_time:
            candidate.secondary_kickoff_time = normalize_kickoff(candidate.secondary_kickoff_time)

        if candidate.date_verified is False:
            gate0_integrity_errors.append(
                f"[BLOCCATO - GATE 0.05: DATE_UNVERIFIED / UNVERIFIED_DATE] {candidate.match_name}: "
                f"data/ora '{candidate.kickoff_time}' non confermata da fonte indipendente."
            )
        elif candidate.secondary_kickoff_time:
            date_ok, date_reason = verify_kickoff_cross_source(
                match_name=candidate.match_name,
                primary_kickoff=candidate.kickoff_time,
                secondary_kickoff=candidate.secondary_kickoff_time,
                require_independent_confirmation=True,
            )
            if not date_ok:
                gate0_integrity_errors.append(
                    f"[BLOCCATO - GATE 0.05: DATE_UNVERIFIED / UNVERIFIED_DATE] {date_reason}"
                )
        elif self.require_verified_date and candidate.date_verified is not True:
            date_ok, date_reason = verify_kickoff_cross_source(
                match_name=candidate.match_name,
                primary_kickoff=candidate.kickoff_time,
                secondary_kickoff=None,
                require_independent_confirmation=True,
            )
            if not date_ok:
                gate0_integrity_errors.append(
                    f"[BLOCCATO - GATE 0.05: DATE_UNVERIFIED / UNVERIFIED_DATE] {date_reason}"
                )

        if gate0_integrity_errors:
            combined_reason = " | ".join(gate0_integrity_errors)
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=0,
                rejection_reason=combined_reason,
                details=combined_reason,
                verdict="BOCCIATO",
                certification_label="BOCCIATO",
            )

        # =====================================================================
        # GATE 0.06: REGOLA #88 - DIVIETO ASSOLUTO SCOMMESSE SU SINGOLI GIOCATORI SENZA FORMAZIONE UFFICIALE TITOLARE DAL 1'
        # =====================================================================
        m_name_raw = candidate.market_name or ""
        m_upper_prop = m_name_raw.upper()
        player_prop_keywords = [
            "SOSTITUTO", "PARATE PORTIERE", "PARATE ", "FALLI COMMESSI", "FALLI SUBITI",
            "SEGNA O FA ASSIST", "SEGNA ALMENO", "RICEVE ALMENO UN CARTELLINO",
            "CARTELLINO O ALMENO", "TIRI IN PORTA (INCL. PALI", "ALMENO 1 TIRO", "ALMENO 2 TIRI", "ALMENO 3 TIRI"
        ]
        netwin_player_match = re.search(r"([A-Za-zÀ-ÿ'\-\s]+,\s*[A-Za-zÀ-ÿ'\-\.\s]+)\s*\(([^)]+)\)", m_name_raw)
        is_player_prop = (
            bool(candidate.player_name)
            or bool(netwin_player_match)
            or candidate.market_type.upper() in {"PLAYER_PROP", "GIOCATORE", "SHOTS_PLAYER", "CARDS_PLAYER", "GOALS_PLAYER", "SAVES_PLAYER", "FOULS_PLAYER"}
            or (any(kw in m_upper_prop for kw in player_prop_keywords) and "SQUADRA 1" not in m_upper_prop and "SQUADRA 2" not in m_upper_prop and "CASA" not in m_upper_prop and "OSPITE" not in m_upper_prop)
        )
        if is_player_prop and not candidate.player_name and netwin_player_match:
            candidate.player_name = netwin_player_match.group(1).strip()
            if not candidate.team_name:
                candidate.team_name = netwin_player_match.group(2).strip()

        if is_player_prop:
            if not candidate.player_name or not candidate.team_name:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=3,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #88: DIVIETO SCOMMESSE GIOCATORE SENZA FORMAZIONE UFFICIALE] '{candidate.market_name}' su '{candidate.match_name}'. "
                        f"È tassativamente vietato scommettere su singoli giocatori se non sono ufficialmente nella formazione ufficiale titolare (Starting Lineups df_li_1_)!"
                    ),
                    details="Violazione Regola #88: mercato giocatore privo di certificazione formazione ufficiale titolare."
                )
            # Verifica immediata distinta ufficiale se presente flashscore_match_id o fixture_id o flag
            if candidate.flashscore_match_id:
                l_status, l_detail, _ = self.checker.check_flashscore_lineup(candidate.flashscore_match_id, candidate.player_name)
            elif candidate.fixture_id:
                l_status, l_detail, _ = self.checker.check_fixture_lineup(candidate.fixture_id, candidate.player_name)
            elif candidate.official_starter_verified:
                l_status, l_detail = "STARTER_CONFIRMED", "Titolare ufficiale verificato"
            else:
                l_status, l_detail = "LINEUP_NOT_OUT", "Formazione ufficiale (df_li_1_) non ancora pubblicata o non verificata"

            if l_status != "STARTER_CONFIRMED":
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=3,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #88: ZERO PLAYER PROPS SENZA FORMAZIONE UFFICIALE TITOLARE DAL 1'] "
                        f"Giocatore '{candidate.player_name}' ({candidate.team_name}) su '{candidate.match_name}' -> Stato: {l_status} ({l_detail}). "
                        f"Regola rigida: non si fanno MAI scommesse su singoli giocatori se non figurano ufficialmente nell'11 titolare della formazione ufficiale!"
                    ),
                    details=f"Violazione Regola #88: {l_status} ({l_detail})"
                )

        # =====================================================================
        # GATE 0.08: REGOLA #82 - DIVIETO ASSOLUTO MOTIVAZIONI H2H OBSOLETE (Anti-Stale-H2H Bias)
        # =====================================================================
        analysis_txt = (candidate.sixth_sense_analysis or "").lower()
        stale_h2h_patterns = [
            r"ultim[ie]\s+[6-9]\s+(precedenti|confronti|h2h|scontri)",
            r"ultim[ie]\s+\d{2,}\s+(precedenti|confronti|h2h|scontri)",
            r"negli\s+ultimi\s+[2-9]\s+anni",
            r"storico\s+h2h\s+pluriennale",
            r"precedenti\s+storici\s+degli\s+ultimi\s+anni",
        ]
        contemporary_tokens = [
            "2026", "2026/27", "questo campionato", "questa stagione", "stagione in corso",
            "p90", "xg", "ppda", "baricentro", "ultime 5 gare", "ultime 6 gare", "forma attuale",
            "continuità tecnica", "contemporan"
        ]
        has_stale_h2h = any(re.search(pat, analysis_txt) for pat in stale_h2h_patterns)
        has_contemporary_context = any(tok in analysis_txt for tok in contemporary_tokens)

        if has_stale_h2h and not has_contemporary_context:
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=0,
                rejection_reason=(
                    f"[BLOCCATO - REGOLA #82: ANTI-STALE-H2H BIAS] Motivazione basata su precedenti H2H remoti su {candidate.match_name}. "
                    f"È tassativamente vietato giustificare selezioni o gemme con serie storiche pluriennali "
                    f"quando rose, staff tecnico e ciclo tattico sono cambiati. "
                    f"Obbligatorio motivare esclusivamente con parametri tattici e telemetria della stagione in corso (2026): "
                    f"xG prodotti/concessi p90, PPDA, altezza del baricentro, volume tiri contemporaneo."
                ),
                details="Violazione Regola #82: serie storiche H2H pluriennali senza validazione tattica della stagione corrente."
            )

        sample_notice = self._early_sample_warning(candidate)
        if isinstance(sample_notice, ValidationReport):
            return sample_notice
        sample_warning = sample_notice

        # =====================================================================
        # GATE 0: DIVIETO 1 O 2 FISSO E COMBO RIGIDE SOTTO QUOTA 1.65 (Protocollo Protezione & Anti-Varianza)
        # =====================================================================
        m_upper = candidate.market_name.strip().upper()
        # Rileva 1X2 secco o combo rigide che impongono la vittoria secca senza doppia chance (es. '1 + Over 1.5')
        is_straight_win_market = (
            candidate.market_type.upper() in ["1X2", "ESITO FINALE", "WINNER"]
            or m_upper in ["1", "2", "1 FISSO", "2 FISSO", "ESITO FINALE 1", "ESITO FINALE 2"]
            or m_upper.startswith("1 +") or m_upper.startswith("2 +")
            or m_upper.startswith("1+") or m_upper.startswith("2+")
            or " 1 + " in m_upper or " 2 + " in m_upper
        )
        # Se c'è una doppia chance (1X, X2, 12) o DNB, la selezione è protetta
        is_protected_dc = ("1X" in m_upper or "X2" in m_upper or "12" in m_upper or "DNB" in m_upper or "DRAW NO BET" in m_upper)
        
        if is_straight_win_market and not is_protected_dc and candidate.bookmaker_odd < 1.65:
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=0,
                rejection_reason=(
                    f"[BLOCCATO - PROTOCOLLO PROTEZIONE: DIVIETO 1/2 FISSO O COMBO RIGIDA SOTTO 1.65] {candidate.market_name} @ {candidate.bookmaker_odd:.2f} su {candidate.match_name}. "
                    f"È tassativamente vietato scommettere su 1 o 2 fisso o su combo non protette (es. '1 + Over 1.5') a quota inferiore a 1.65 "
                    f"per l'eccessiva esposizione a pareggi ed episodi casuali (es. Athletic Bilbao 1-1, America de Cali 1-1). "
                    f"Sostituire obbligatoriamente con opzioni protette: Doppia Chance (1X/X2), Combo '1X + MultiGol 1-4', DNB o MultiGol Squadra."
                ),
                details="Quota < 1.65 su segno 1 o 2 secco o combo rigida non offre margine sufficiente a coprire il rischio pareggio."
            )

        # =====================================================================
        # GATE 0.1: REGOLA #80 - DIVIETO UNDER & CONTRO-FAVORITA SU CORAZZATE (Anti-Small-Sample Bias)
        # =====================================================================
        # Se la favorita è schiacciante (quota pre-match <= 1.35 o club/nazionale dominante),
        # è severamente vietato proporre mercati a favore della sfavorita o Under rigidi
        # scaturiti da distorsioni di campioni corti (es. 1-2 giornate).
        dominant_powerhouses = [
            "GERMANIA", "GERMANY", "MANCHESTER CITY", "MAN CITY", "BAYERN", "REAL MADRID",
            "BARCELONA", "BARCELLONA", "PSG", "PARIS", "INTER", "ARSENAL", "LIVERPOOL"
        ]
        is_powerhouse_match = any(p in candidate.match_name.upper() for p in dominant_powerhouses)
        is_heavy_favorite = (
            (candidate.pre_match_odd_favorite is not None and candidate.pre_match_odd_favorite <= 1.35)
            or (is_powerhouse_match and (" VS " in candidate.match_name.upper() and candidate.match_name.upper().startswith(tuple(dominant_powerhouses))))
        )
        if is_heavy_favorite:
            # Mercati contro la favorita vietati
            is_anti_favorite = (
                "X2" in m_upper or m_upper.startswith("2") or " 2 " in m_upper
                or "2 O " in m_upper or "X2 O " in m_upper
                or ("OSPITE" in m_upper and ("MULTIGOL" in m_upper and ("2-" in m_upper or "3-" in m_upper)))
            )
            # Mercati Under stretti vietati
            is_strict_under = (
                "UNDER 2.5" in m_upper or "UNDER 1.5" in m_upper
                or "MULTIGOL 0-1" in m_upper or "MULTIGOL 0-2" in m_upper
                or "UNDER 3.5" in m_upper
            )
            if is_anti_favorite or is_strict_under:
                reason_type = "MERCATO CONTRO-FAVORITA" if is_anti_favorite else "UNDER STRETTO SU ATTACCO DOMINANTE"
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #80: ANTI-SMALL-SAMPLE BIAS & {reason_type}] {candidate.market_name} su {candidate.match_name}. "
                        f"Per corazzate o favorite schiaccianti (quota pre-match <= 1.35) è tassativamente vietato "
                        f"proporre esiti contro la favorita o forzare Under generati da micro-campioni storici (Lezione Germania post-Grecia). "
                        f"Sostituire obbligatoriamente con opzioni a trazione anteriore protetta: '1X + MultiGol 2-5', 'MultiGol 2-5 Casa' o '1X + Over 1.5'."
                    ),
                    details="Violazione Regola #80: mercati contro la favorita o Under stretti su squadra dominante vietati."
                )

        # =====================================================================
        # GATE 0.2: REGOLA #56 - BAN TOTALE SECONDE DIVISIONI, CAMPIONATI MINORI & SQUADRE RISERVE/B
        # =====================================================================
        # Divieto assoluto di Seconde Categorie (Serie B, Ligue 2, LaLiga 2, Eerste Divisie, ecc.)
        # e squadre riserve (Jong, II, 2, B, Castilla, Primavera, Next Pro, ecc.)
        text_to_check = f"{candidate.tournament or ''} {candidate.match_name or ''}".upper()
        
        banned_leagues_keywords = [
            "SERIE B", "LIGUE 2", "LALIGA 2", "LA LIGA 2", "2. BUNDESLIGA", "2.BUNDESLIGA",
            "CHAMPIONSHIP", "LEAGUE ONE", "LEAGUE TWO", "EERSTE DIVISIE", "PRIMERA NACIONAL",
            "PRIMERA B", "PRIMERA C", "PRIMERA D", "METROPOLITANA", "TORNEO FEDERAL", "SEGUNDA", "SECOND DIVISION", "MLS NEXT PRO", "ISTHMIAN", "SOUTHERN LEAGUE",
            "REGIONALLIGA", "SERIE C", "SERIE D", "AMATORI", "DILETTANTI", "NATIONAL LEAGUE"
        ]
        banned_reserve_keywords = [
            "JONG ", "JONG-", " II", " 2", " B ", "BARÇA ATLÈTIC", "BARCELONA ATLÈTIC", "BILBAO ATHLETIC",
            "BARCA ATLETIC", " CASTILLA", " U21", " U23", " U19", " PRIMAVERA", " RISERVE", " RESERVES"
        ]
        
        text_for_reserves = text_to_check.replace("WILLEM II", "WILLEM_CLUB")
        for _nl_token in (
            "NATIONS LEAGUE - LEAGUE A",
            "NATIONS LEAGUE - LEAGUE B",
            "NATIONS LEAGUE - LEAGUE C",
            "NATIONS LEAGUE - LEAGUE D",
            "NATIONS LEAGUE LEAGUE A",
            "NATIONS LEAGUE LEAGUE B",
            "NATIONS LEAGUE LEAGUE C",
            "NATIONS LEAGUE LEAGUE D",
        ):
            text_for_reserves = text_for_reserves.replace(_nl_token, "NATIONS_LEAGUE_UEFA")

        text_for_leagues = (
            text_to_check
            .replace("PRIMERA DIVISION", "PRIMERA_DIVISION_TIER1")
            .replace("PRIMERA DIVISIÓN", "PRIMERA_DIVISION_TIER1")
        )
        is_banned_tier2 = any(kw in text_for_leagues for kw in banned_leagues_keywords)
        is_banned_reserve = any(kw in text_for_reserves for kw in banned_reserve_keywords)
        
        if is_banned_tier2 or is_banned_reserve:
            banned_reason_type = "SECONDA CATEGORIA / SERIE B" if is_banned_tier2 else "SQUADRA RISERVE / B TEAM"
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=0,
                rejection_reason=(
                    f"[BLOCCATO - REGOLA #56: BAN SECONDE DIVISIONI & SQUADRE B/RISERVE] "
                    f"Rilevato '{candidate.tournament}' / '{candidate.match_name}' ({banned_reason_type}). "
                    f"È tassativamente vietato scommettere su seconde divisioni, campionati minori e squadre riserve/giovanili. "
                    f"Ammesse esclusivamente le Prime Divisioni Nazionali d'Élite (Tier 1) e Coppe Ufficiali UEFA/FIFA."
                ),
                details="Violazione Regola #56: selezione appartenente a categoria minore o squadra riserve.",
                verdict="BOCCIATO",
                certification_label="BOCCIATO",
            )

        # Guardia anti-contraddizione perimetro (Punto 4): cross-check lega REALE delle squadre
        # anche quando la stringa `tournament` dichiara una lega Tier 1 ammessa.
        _h_side, _a_side = _split_match_teams(candidate.match_name)
        _real_h = home_team_league or _lookup_team_league(_h_side, self.team_league_map)
        _real_a = away_team_league or _lookup_team_league(_a_side, self.team_league_map)
        _real_banned = [
            f"{side}='{lg}'"
            for side, lg in ((_h_side or "Casa", _real_h), (_a_side or "Ospite", _real_a))
            if lg and is_banned_second_division_league(lg)
        ]
        if _real_banned and not any(k in (candidate.tournament or "").lower() for k in ("coppa", "copa", "cup", "pokal")):
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=0,
                rejection_reason=(
                    f"[BLOCCATO - GATE 0.2: LEAGUE_MISMATCH / PERIMETRO REGOLA #56] "
                    f"'{candidate.match_name}' è etichettato '{candidate.tournament}', ma la lega reale "
                    f"in team_league_2026 è bandita ({', '.join(_real_banned)})."
                ),
                details=f"LEAGUE_MISMATCH perimetro: {', '.join(_real_banned)}",
                verdict="BOCCIATO",
                certification_label="BOCCIATO",
            )

        # =====================================================================
        # GATE 0.3: REGOLA #67 - FATTORE AMBIENTALE AD ALTA TOSSICITÀ NELLE COPPE EUROPEE
        # =====================================================================
        # Divieto assoluto di scommettere su esiti favorevoli alla squadra in trasferta (2, X2, X2+MG)
        # contro squadre turche, greche o balcaniche in casa nelle coppe europee UEFA (Champions, EL, Conference).
        tournament_upper = (candidate.tournament or "").upper()
        is_uefa_cup = any(c in tournament_upper for c in ["CHAMPIONS", "EUROPA LEAGUE", "CONFERENCE", "UEFA", "INTERNAZIONALI"])
        hostile_home_teams = [
            "BESIKTAS", "GALATASARAY", "FENERBAHCE", "TRABZONSPOR",
            "OLYMPIACOS", "OLYMPIAKOS", "PANATHINAIKOS", "PAOK", "AEK",
            "CRVENA ZVEZDA", "STELLA ROSSA", "PARTIZAN"
        ]
        home_team_name = (
            candidate.team_name if candidate.team_name
            else candidate.match_name.split(" vs ")[0] if " vs " in candidate.match_name
            else candidate.match_name.split(" - ")[0]
        ).upper()
        is_hostile_home = any(t in home_team_name for t in hostile_home_teams)
        is_away_favoring_pick = ("X2" in m_upper or " 2" in m_upper or m_upper.startswith("2") or "OSPITE" in m_upper)

        if is_uefa_cup and is_hostile_home and is_away_favoring_pick:
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=0,
                rejection_reason=(
                    f"[BLOCCATO - REGOLA #67: BAN ESITO ESTERNO IN AMBIENTE AD ALTA TOSSICITÀ] {candidate.market_name} su {candidate.match_name}. "
                    f"Nelle notti di coppa europea è tassativamente vietato scommettere su esiti a favore della squadra in trasferta "
                    f"(2 fisso, X2, X2 + MultiGol) nei campi caldi di Turchia, Grecia o Balcani (Lezione Besiktas 4-1 Marsiglia). "
                    f"La pressione acustica e l'intensità ambientale azzerano i modelli convenzionali di xG generando crolli ad alta varianza."
                ),
                details=f"Ambiente ostile rilevato ({home_team_name}) in competizione UEFA."
            )

        # =====================================================================
        # GATE 0.5: REGOLA #45 - FILTRO VOLUME OFFENSIVO SUI CORNER
        # =====================================================================
        is_corner_market = (
            candidate.market_type.upper() == "CORNER"
            or "CORNER" in candidate.market_name.upper()
            or "ANGOLO" in candidate.market_name.upper()
        )
        if is_corner_market:
            if candidate.team_avg_shots is not None and candidate.team_avg_shots < 18.0:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #45: VOLUME TIRI INSUFFICIENTE PER CORNER] {candidate.market_name} su {candidate.match_name}. "
                        f"Media tiri registrata: {candidate.team_avg_shots:.1f} (soglia minima vincolante: >= 18.0 tiri/gara). "
                        f"Squadre con possesso orizzontale o basso volume di conclusioni sono vietate per i corner (Lezione Liverpool-Fulham 4-8 corners)."
                    ),
                    details=f"Tiri squadra: {candidate.team_avg_shots:.1f}/partita < 18.0 soglia minima."
                )

        # =====================================================================
        # GATE 0.6: REGOLA #66 - GAME-STATE BIAS SUI CORNER (Anti-Blowout Corner Trap)
        # =====================================================================
        # Se la favorita è schiacciante (quota pre-match <= 1.35 con alto rischio di 3-0 / 4-0 rapido),
        # vietare linee Over Corner di squadra elevate (Over >= 6.5 Corner)
        # perché quando la gara va in ghiaccio nel 1° tempo, l'intensità balistica del 2° tempo crolla.
        is_team_corner_high_line = (
            is_corner_market
            and any(w in m_upper for w in ["SQUADRA", "CASA", "OSPITE", "TEAM"])
            and any(line in m_upper for line in ["6.5", "7.5", "8.5", "9.5"])
            and "OVER" in m_upper
        )
        if is_team_corner_high_line:
            is_blowout_risk = (
                candidate.bookmaker_odd < 1.35
                or (candidate.pre_match_odd_favorite is not None and candidate.pre_match_odd_favorite <= 1.35)
            )
            if is_blowout_risk:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #66: GAME-STATE BIAS SUI CORNER] {candidate.market_name} su {candidate.match_name}. "
                        f"Le linee Over Corner elevate di squadra (Over >= 6.5) sono vietate per favorite da possibile goleada rapida "
                        f"(Lezione Crystal Palace 4-0 Lech Poznan: 4 corner nel 1°T, solo 2 nella ripresa sul match già chiuso, fermandosi a 6). "
                        f"Sostituire con linee conservative (max Over 4.5/5.5) o mercati aperti sui gol."
                    ),
                    details="Rischio crollo produzione corner nella ripresa per partita già decisa nel primo tempo."
                )

        # =====================================================================
        # GATE 0.75: REGOLA #48 - FILTRO TETTO MASSIMO SU ATTACCHI DEVASTANTI (Anti-Ceiling Trap)
        # =====================================================================
        # Se una squadra è una macchina da gol (es. Barcellona di Flick, Bayern, Man City) contro una difesa debole,
        # vietare mercati con tetto massimo a 3 gol (MultiGol 1-3) per il rischio concreto di goleada (4-0, 5-0, 4-1).
        dominant_blowout_teams = ["BARCELONA", "BARCELLONA", "BAYERN", "MANCHESTER CITY", "MAN CITY", "REAL MADRID", "PSG", "PARIS"]
        has_dominant_offense = any(t in candidate.match_name.upper() for t in dominant_blowout_teams)
        is_narrow_ceiling_market = "1-3" in candidate.market_name or "UNDER 2.5" in candidate.market_name.upper()
        
        if has_dominant_offense and is_narrow_ceiling_market and "MULTIGOL" in candidate.market_name.upper():
            # Se la squadra dominante è quella a cui si applica il multigol
            team_affected = any(t in candidate.market_name.upper() for t in dominant_blowout_teams)
            if team_affected:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - ANTI-CEILING TRAP: TETTO MASSIMO SU ATTACCO DEVASTANTE] {candidate.market_name} su {candidate.match_name}. "
                        f"Squadre con attacchi ad altissima produzione (Barça, Bayern, Man City) contro difese deboli hanno oltre il 22% di rischio goleada (4+ gol). "
                        f"È vietato imporre un tetto a 3 gol. Usare mercati aperti verso l'alto: '2 + Over 1.5', 'Over 1.5 Squadra' o 'X2 + Over 1.5'."
                    ),
                    details="Rischio concreto di sconfitta per troppi gol segnati dalla favorita (4-0, 5-0, 4-1)."
                )

        # =====================================================================
        # GATE 0.8: REGOLA #49 - DIVIETO ASSOLUTO ALLUCINAZIONE NOMINALE & AUDIT ANAGRAFICO TESTO
        # =====================================================================
        if candidate.sixth_sense_analysis:
            passed_text_audit, entity_violations = self.checker.audit_text_entities(
                text=candidate.sixth_sense_analysis,
                match_name=candidate.match_name,
                home_team=candidate.team_name if candidate.team_name else None
            )
            if not passed_text_audit:
                violations_str = " | ".join(entity_violations)
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #49: ALLUCINAZIONE NOMINALE NON CERTIFICATA] {violations_str}. "
                        f"È tassativamente vietato citare giocatori trasferiti o appartenenti ad altre squadre (Memoria parametrica pregressa vietata!). "
                        f"Riscrivere l'analisi con parametri oggettivi di squadra o con la rosa reale 2026/27."
                    ),
                    details=f"Violazioni anagrafiche riscontrate nel Sesto Senso: {violations_str}"
                )

        # =====================================================================
        # GATE 0.85: REGOLA #51 - FILTRO "CORTO MUSO" & DIVIETO OVER 1.5 SU SQUADRE PRAGMATICHE
        # =====================================================================
        pragmatic_keywords = ["corto muso", "simeone", "gestione corta", "blocco basso", "pragmatismo difensivo"]
        is_pragmatic_context = any(pk in (candidate.sixth_sense_analysis or "").lower() for pk in pragmatic_keywords)
        
        team_lower = (candidate.team_name or candidate.match_name or "").lower()
        # Squadre ad alta vocazione pragmatica/corto muso (es. Atlético Madrid di Simeone, o contesti blocco basso)
        if "atletico" in team_lower or is_pragmatic_context:
            m_upper = candidate.market_name.upper()
            if "OVER 1.5" in m_upper or "OV 1.5" in m_upper or "+ OVER 1.5" in m_upper:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #51: FILTRO CORTO MUSO (SIMEONE/PRAGMATISMO)] Il mercato '{candidate.market_name}' "
                        f"su '{candidate.match_name}' impone la condizione Over 1.5, escludendo l'1-0 o lo 0-1. "
                        f"Sotto la guida di tecnici pragmatici (come Simeone all'Atlético), una volta in vantaggio "
                        f"la squadra abbassa il ritmo e congela il minimo scarto (frequenza 1-0/0-1 oltre il 25%). "
                        f"Obbligo tassativo di sostituire con mercati resilienti che coprono l'1-0: "
                        f"'1X + MultiGol 1-5', '1 Fisso', 'MultiGol 1-3 Squadra' o '1X + Under 3.5'!"
                    ),
                    details="Vietato imporre Over 1.5 escludendo l'1-0/0-1 su squadre a gestione pragmatica 'corto muso'."
                )

        # =====================================================================
        # GATE 0.9: REGOLA #71 - CHECK SUL MERCATO PIÙ ADATTO IN BASE AL CAMPIONATO E ALLA SQUADRA
        # =====================================================================
        from services.analysis.league_dna_market_matcher import LeagueDNAMarketMatcher
        dna_matcher = LeagueDNAMarketMatcher()
        league_target = candidate.tournament or candidate.match_name or ""
        
        # Estrai home e away da match_name
        parts = candidate.match_name.split(" vs ") if " vs " in candidate.match_name else candidate.match_name.split(" - ")
        h_team = parts[0].strip() if len(parts) >= 1 else candidate.team_name or ""
        a_team = parts[1].strip() if len(parts) >= 2 else ""

        dna_res = dna_matcher.check_market_suitability(
            league=league_target,
            home_team=h_team,
            away_team=a_team,
            market_name=candidate.market_name,
            market_category=candidate.market_type,
            bookmaker_odd=candidate.bookmaker_odd
        )
        if dna_res.is_prohibited:
            alts = ", ".join(dna_res.recommended_alternatives) if dna_res.recommended_alternatives else "Consultare matrice DNA"
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=0,
                rejection_reason=(
                    f"[BLOCCATO - REGOLA #71: INCOMPATIBILITÀ CON DNA CAMPIONATO & SQUADRA] {dna_res.tactical_rationale} "
                    f"Rifiuto: {dna_res.rejection_reason}. Alternative raccomandate da DNA Tattico: ⭐ {alts}."
                ),
                details=f"Incompatibilità tra mercato '{candidate.market_name}' e DNA tattico ({dna_res.league_cluster} / {dna_res.team_archetype})."
            )

        # =====================================================================
        # GATE 0.95: REGOLA #55 - PROTOCOLLO FERREO DI CONSULTAZIONE FONTI REALI & SCONTRI EQUILIBRATI
        # =====================================================================
        # 1. Se fonti reali non sono state verificate esplicitamente, risolvi automaticamente da telemetria oggettiva
        if not candidate.verified_sources_checked:
            has_xg = candidate.xg_home is not None and candidate.xg_away is not None
            has_matches = candidate.home_matches_played is not None and candidate.home_matches_played >= 3
            if has_xg or has_matches:
                candidate.verified_sources_checked = True
                candidate.verified_source_notes = candidate.verified_source_notes or "Telemetria oggettiva verificata (xG / baselines storiche 2026)"
            else:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #55: MANCATA CONSULTAZIONE FONTI REALI OBIETTIVE] "
                        f"Per la partita '{candidate.match_name}' non sono state verificate le statistiche reali su FootyStats/Sofascore. "
                        f"Divieto assoluto di scommesse basate su memoria parametrica o supposizioni."
                    ),
                    details="Verifica fonti reali (classifica, forma, H2H) obbligatoria pre-schedina."
                )

        # 2. Se scontro diretto equilibrato (delta punti <= 3), vietare 1 o 2 secco
        if candidate.verified_standings_delta is not None and abs(candidate.verified_standings_delta) <= 3:
            m_upper = candidate.market_name.upper()
            if candidate.market_type.upper() in ["1X2", "1", "2"] or m_upper in ["1", "2"]:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=0,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #55: SCONTRO DIRETTO EQUILIBRATO (Δ PUNTI <= 3)] "
                        f"La partita '{candidate.match_name}' presenta un divario di soli {abs(candidate.verified_standings_delta)} punti. "
                        f"In scontri diretti equilibrati è TASSATIVAMENTE VIETATO esporsi su 1 o 2 fisso (Lezione Red Star-Metz). "
                        f"Obbligo di usare mercati protetti: Doppia Chance, MultiGol 1-4, Under 3.5."
                    ),
                    details=f"Δ Punti = {abs(candidate.verified_standings_delta)} <= 3. Scontro equilibrato ad alta volatilità."
                )

        # =====================================================================
        # FASE 1, 2, 3: CONTROLLO ANAGRAFICO, SANITARIO & FORMAZIONI UFFICIALI (REGOLA #88)
        # =====================================================================
        # Auto-rilevamento Player Prop anche se player_name non è stato valorizzato esplicitamente
        m_name_raw = candidate.market_name or ""
        m_upper_prop = m_name_raw.upper()
        player_prop_keywords = [
            "SOSTITUTO", "PARATE PORTIERE", "PARATE ", "FALLI COMMESSI", "FALLI SUBITI",
            "SEGNA O FA ASSIST", "SEGNA ALMENO", "RICEVE ALMENO UN CARTELLINO",
            "CARTELLINO O ALMENO", "TIRI IN PORTA (INCL. PALI", "ALMENO 1 TIRO", "ALMENO 2 TIRI", "ALMENO 3 TIRI"
        ]
        # Pattern "Cognome, Nome (Squadra)" tipico dei mercati giocatore Netwin
        netwin_player_match = re.search(r"([A-Za-zÀ-ÿ'\-\s]+,\s*[A-Za-zÀ-ÿ'\-\.\s]+)\s*\(([^)]+)\)", m_name_raw)
        is_player_prop = (
            bool(candidate.player_name)
            or bool(netwin_player_match)
            or candidate.market_type.upper() in {"PLAYER_PROP", "GIOCATORE", "SHOTS_PLAYER", "CARDS_PLAYER", "GOALS_PLAYER", "SAVES_PLAYER", "FOULS_PLAYER"}
            or (any(kw in m_upper_prop for kw in player_prop_keywords) and "SQUADRA 1" not in m_upper_prop and "SQUADRA 2" not in m_upper_prop and "CASA" not in m_upper_prop and "OSPITE" not in m_upper_prop)
        )

        if is_player_prop and not candidate.player_name and netwin_player_match:
            candidate.player_name = netwin_player_match.group(1).strip()
            if not candidate.team_name:
                candidate.team_name = netwin_player_match.group(2).strip()

        if is_player_prop:
            # Regola #88: Se è una Player Prop ma non sono stati specificati né player_name né verifica formazione ufficiale -> BLOCCO IMMEDIATO
            if not candidate.player_name or not candidate.team_name:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=3,
                    rejection_reason=(
                        f"[BLOCCATO - REGOLA #88: DIVIETO SCOMMESSE GIOCATORE SENZA FORMAZIONE UFFICIALE] '{candidate.market_name}' su '{candidate.match_name}'. "
                        f"Rilevato mercato su singolo giocatore privo di anagrafica e verifica formazione ufficiale (Starting Lineups df_li_1_). "
                        f"È tassativamente vietato scommettere su singoli giocatori se non sono ufficialmente nell'11 titolare!"
                    ),
                    details="Violazione Regola #88: mercato giocatore privo di certificazione formazione ufficiale titolare."
                )

            audit = self.checker.full_player_audit(
                player_name=candidate.player_name,
                team_name=candidate.team_name,
                fixture_id=candidate.fixture_id,
                flashscore_match_id=candidate.flashscore_match_id,
                official_starter_verified=candidate.official_starter_verified,
            )

            # Fase 1: Roster check
            if not audit.in_squad:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=1,
                    rejection_reason=audit.rejection_reason,
                    details=f"Il giocatore non appartiene alla rosa 2026/27 di {candidate.team_name}."
                )

            # Fase 2: Infortuni / Squalifiche
            if audit.is_injured_or_suspended:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=2,
                    rejection_reason=audit.rejection_reason,
                    details=f"Il giocatore è indisponibile per infortunio o squalifica ({audit.injury_reason})."
                )

            # Fase 3: Lineup Ufficiale (Regola #88 — Obbligo Titolare dal 1' nella formazione ufficiale)
            if not audit.can_bet_player_prop or audit.lineup_status != "STARTER_CONFIRMED":
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=3,
                    rejection_reason=audit.rejection_reason or (
                        f"[BLOCCATO - REGOLA #88: NON TITOLARE NELLA FORMAZIONE UFFICIALE] {candidate.player_name} ({candidate.team_name}) "
                        f"non è certificato nell'11 titolare ufficiale (Stato: {audit.lineup_status})."
                    ),
                    details=f"Stato formazione: {audit.lineup_status}."
                )


        # =====================================================================
        # FASE 4: SESTO SENSO & AUDIT CONTESTUALE (OBBLIGATORIO)
        # =====================================================================
        if not candidate.sixth_sense_analysis or len(candidate.sixth_sense_analysis.strip()) < 15:
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=4,
                rejection_reason=(
                    f"[BLOCCATO - FASE 4: SESTO SENSO MANCANTE] {candidate.match_name}. "
                    f"È tassativamente vietato proporre mercati senza aver prima compilato l'analisi del Sesto Senso "
                    f"(rassegna stampa, clima spogliatoio, motivazione, trappole tattiche e rotazioni)!"
                ),
                details="Manca la colonna motivazione tattica e Sesto Senso.",
                verdict="BOCCIATO",
                certification_label="BOCCIATO",
            )

        # BUG 2 & Punto 3 (Fail-Closed): Audit coerenza narrativa Sesto Senso rispetto a standings verificate
        if self.strict_certification_mode and candidate.standings is None and not candidate.require_verified_standings_framing:
            nar_ok, nar_reason, _ = audit_sixth_sense_narrative(
                candidate.sixth_sense_analysis,
                standings=None,
                match_name=candidate.match_name,
                require_standings_for_framing=True,
            )
            extra_nar = f" | {nar_reason}" if not nar_ok else ""
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=4,
                rejection_reason=(
                    f"[BLOCCATO - FASE 4: UNVERIFIED_STANDINGS] {candidate.match_name}: "
                    f"mancano standings verificate (e require_verified_standings_framing non è attivo) "
                    f"per validare il razionale Sesto Senso.{extra_nar}"
                ),
                details=f"UNVERIFIED_STANDINGS{extra_nar}",
                sixth_sense_summary=candidate.sixth_sense_analysis,
                verdict="BOCCIATO",
                certification_label="BOCCIATO",
            )

        if candidate.standings is not None or candidate.require_verified_standings_framing or self.strict_certification_mode:
            nar_ok, nar_reason, _ = audit_sixth_sense_narrative(
                candidate.sixth_sense_analysis,
                standings=candidate.standings,
                match_name=candidate.match_name,
                require_standings_for_framing=(
                    candidate.require_verified_standings_framing or self.strict_certification_mode
                ),
            )
            if not nar_ok:
                tag = "UNVERIFIED_STANDINGS / STANDINGS_FRAMING_MISMATCH" if candidate.standings is None else "STANDINGS_FRAMING_MISMATCH"
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=4,
                    rejection_reason=f"[BLOCCATO - FASE 4: {tag}] {nar_reason}",
                    details=nar_reason,
                    sixth_sense_summary=candidate.sixth_sense_analysis,
                    verdict="BOCCIATO",
                    certification_label="BOCCIATO",
                )

        # Audit Semantico Automatico via Hugging Face SportsBERT RAG
        try:
            from services.nlp.sports_semantic_rag import get_sports_semantic_rag
            rag = get_sports_semantic_rag()
            sem_report = rag.audit_text_semantics(candidate.sixth_sense_analysis, threshold=0.65)
            known_risk_keys = {"ROTATION_RISK", "SLOW_START", "LOW_MOTIVATION", "INJURY_ALARM"}
            for sem_flag in sem_report.get("flags", []):
                if sem_flag in known_risk_keys and sem_flag not in candidate.sixth_sense_risk_flags:
                    candidate.sixth_sense_risk_flags.append(sem_flag)
        except Exception:
            pass

        # Controllo coppe infrasettimanali
        risk_flags_upper = [f.upper() for f in candidate.sixth_sense_risk_flags]
        has_cup = candidate.has_upcoming_midweek_cup or "MIDWEEK_CUP" in risk_flags_upper
        is_first_half_under = any(w in candidate.market_name.lower() for w in ["under", "multigol 0-1", "multigol 0-2", "0-1", "0-2"])
        if has_cup and (candidate.is_intermediate_deadline or candidate.is_first_half_only or candidate.is_compound_time_market) and not is_first_half_under:
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=4,
                rejection_reason=(
                    f"[BLOCCATO - SESTO SENSO: TURNOVER PRE-COPPA & AVVIO DIESEL] {candidate.match_name} ha un impegno europeo nei giorni successivi. "
                    f"Tassativamente vietati mercati 1° tempo over o mercati rigidi sui due tempi a quota compressa (Lezione Sunderland-Arsenal 0-0 HT)!"
                ),
                sixth_sense_summary=candidate.sixth_sense_analysis,
                verdict="BOCCIATO",
                certification_label="BOCCIATO",
            )

        # Controllo bandiere rosse Sesto Senso
        for flag in candidate.sixth_sense_risk_flags:
            flag_upper = flag.upper()
            if flag_upper == "ROTATION_RISK" and (candidate.player_name or candidate.is_compound_time_market or is_straight_win_market):
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=4,
                    rejection_reason=f"[BLOCCATO - SESTO SENSO: RISCHIO TURNOVER] Rilevato turnover massiccio per {candidate.match_name}!",
                    sixth_sense_summary=candidate.sixth_sense_analysis,
                    verdict="BOCCIATO",
                    certification_label="BOCCIATO",
                )
            if flag_upper == "SLOW_START" and (candidate.is_intermediate_deadline or candidate.is_first_half_only) and not is_first_half_under:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=4,
                    rejection_reason=f"[BLOCCATO - SESTO SENSO: AVVIO DIESEL] Rilevato rischio primo tempo bloccato/a bassi ritmi per {candidate.match_name}!",
                    sixth_sense_summary=candidate.sixth_sense_analysis,
                    verdict="BOCCIATO",
                    certification_label="BOCCIATO",
                )
            if flag_upper == "LOW_MOTIVATION" and candidate.bookmaker_odd < 1.45:
                return ValidationReport(
                    passed=False,
                    candidate=candidate,
                    stage_failed=4,
                    rejection_reason=f"[BLOCCATO - SESTO SENSO: SQUADRA APPAGATA] Partita senza stimoli di classifica per la favorita ({candidate.match_name})!",
                    sixth_sense_summary=candidate.sixth_sense_analysis,
                    verdict="BOCCIATO",
                    certification_label="BOCCIATO",
                )

        # =====================================================================
        # FASE 5 & 6: CALCOLO MATEMATICO ED EDGE REALE
        # =====================================================================
        p_real, edge, math_report = self.calculate_joint_probability(candidate)
        if p_real is None:
            return ValidationReport(
                passed=False,
                candidate=candidate,
                stage_failed=5,
                rejection_reason=(
                    f"[BLOCCATO - FASE 5: PROBABILITÀ NON CALCOLATA DAL MOTORE] {candidate.market_name} su {candidate.match_name}. "
                    f"{math_report}"
                ),
                details=math_report,
                sixth_sense_summary=candidate.sixth_sense_analysis,
                verdict="BOCCIATO",
                certification_label="BOCCIATO",
            )
        fair_odd = 1.0 / max(0.001, p_real)

        # =====================================================================
        # FASE 6: VALUTAZIONE EDGE, VERDETTO E LABEL DINAMICA (BUG 4)
        # =====================================================================
        verdict, cert_label = self.classify_edge(edge)
        edge_warning = None
        if edge < self.min_certification_edge:
            edge_warning = (
                f"[AVVISO EDGE INFORMATIVO] Edge {edge*100:+.1f}% sotto +{self.min_certification_edge*100:.1f}% "
                f"(etichetta: {cert_label}). Quota @{candidate.bookmaker_odd:.2f} vs fair @{fair_odd:.2f}."
            )

        if p_real < self.MIN_LEG_PROBABILITY_THRESHOLD:
            probability_warning = (
                f"[AVVISO PROBABILITÀ INFORMATIVO] Probabilità reale {p_real*100:.1f}% sotto il 72%. "
                f"La selezione resta prezzabile: la soglia è un'etichetta, non una bocciatura."
            )
            edge_warning = f"{edge_warning} | {probability_warning}" if edge_warning else probability_warning

        # =====================================================================
        # GATE 6.5: NETWIN AGGIO SENTINEL (Informativo / Warning Only)
        # =====================================================================
        netwin_odd = candidate.netwin_actual_odd
        if netwin_odd is None:
            # Query automatica della cache quote reali Netwin
            cached_odd = self.netwin_checker.get_netwin_odd(candidate.match_name, candidate.market_name, fallback_odd=None)
            if cached_odd is not None:
                netwin_odd = float(cached_odd)
                candidate.netwin_actual_odd = netwin_odd

        if netwin_odd is not None:
            netwin_edge = (p_real * netwin_odd) - 1.0
            if netwin_edge < self.min_certification_edge:
                netwin_warn = (
                    f"[AVVISO NETWIN AGGIO INFORMATIVO] Quota proposta @{candidate.bookmaker_odd:.2f} tagliata a @{netwin_odd:.2f} su Netwin. "
                    f"Edge risultante: {netwin_edge*100:+.1f}%."
                )
                edge_warning = f"{edge_warning} | {netwin_warn}" if edge_warning else netwin_warn

        # =====================================================================
        # FASE 7: VALUTAZIONE STRUTTURALE DI MERCATO (Regola 45' rimossa)
        # =====================================================================
        # Rimossa la trappola anti-scadenza 45' su direttiva utente: i mercati
        # 1° Tempo sono pienamente ammessi e prezzati matematicamente via Poisson.

        if sample_warning:
            edge_warning = f"{edge_warning} | {sample_warning}" if edge_warning else sample_warning

        # Esito singolo candidato con verdetto e label dinamica sull'edge reale
        return ValidationReport(
            passed=True,
            candidate=candidate,
            stage_failed=None,
            rejection_reason=None,
            real_probability=p_real,
            fair_odds=fair_odd,
            mathematical_edge=edge,
            details=math_report,
            sixth_sense_summary=candidate.sixth_sense_analysis,
            edge_warning=edge_warning,
            verdict=verdict,
            certification_label=cert_label,
        )

    def calculate_recommended_stake(
        self,
        current_bankroll: float,
        total_odds: float,
        num_selections: int,
        estimated_prob: Optional[float] = None,
    ) -> float:
        """
        FASE 8: stake calcolato esclusivamente su bankroll e probabilità congiunta
        del ticket (tetto max 8% del bankroll, fascia operativa 5-8% proporzionale a p).
        L'edge è esclusivamente informativo e NON entra mai nel calcolo dello stake.
        """
        del total_odds, num_selections
        if current_bankroll <= 0 or not estimated_prob or estimated_prob <= 0:
            return 0.0

        p = min(max(float(estimated_prob), 0.0), 1.0)
        cap_pct = self.MAX_TICKET_BANKROLL_PCT  # 0.08 (8% max bankroll)
        # Scala lineare sulla probabilità congiunta dentro il tetto dell'8% (es. p=0.50 -> 4%, p>=0.75 -> 6%-8%)
        target_pct = min(cap_pct, max(0.02, p * cap_pct))
        cap_eur = current_bankroll * cap_pct
        raw_stake = current_bankroll * target_pct
        stake = math.floor(raw_stake * 2.0 + 1e-9) / 2.0
        book_min = 2.0 if current_bankroll >= 20.0 else 1.0
        if stake < book_min and book_min <= cap_eur + 1e-9:
            stake = book_min
        elif stake > cap_eur + 1e-9:
            stake = math.floor(cap_eur * 2.0 + 1e-9) / 2.0
        return round(max(0.0, stake), 2)

    def validate_ticket(
        self,
        candidates: List[MarketCandidate],
        current_bankroll: float,
        proposed_stake: Optional[float] = None,
        ticket_title: Optional[str] = None,
        enable_cloud_audit: bool = True,
        strict_ai_block: bool = False,
    ) -> TicketValidationReport:
        """
        Audit di Livello Ticket: valida tutte le selezioni ed applica i vincoli di schedina.
        - Protocollo Continuità: Max 3-4 selezioni per ticket (5+ selezioni tassativamente vietate).
        - BUG 3 (Invariante Quota/Verdetto): solo selezioni approvate (STELLA/OCCHIO) entrano
          nel prodotto della quota totale e vincita potenziale; ogni selezione CROCE viene esclusa
          dal prodotto e boccia hard il ticket.
        - BUG 4 (Soglia Edge Dinamica): etichetta ticket CERTIFICATO VALUE (TIER-1) solo se tutte
          le selezioni superano `min_certification_edge`, altrimenti LOW-RISK / NO-EDGE o BOCCIATO.
        - Staking Management: Max 8% del bankroll per singolo ticket.
        enable_cloud_audit e strict_ai_block restano nel contratto dei chiamanti e non fanno rete.
        """
        rejection_reasons: List[str] = []
        legs_reports: List[ValidationReport] = []
        approved_reports: List[ValidationReport] = []
        excluded_legs: List[ValidationReport] = []
        total_odds = 1.0
        passed_candidates: List[MarketCandidate] = []

        # Vincolo 0 (Regola #76): Data e ora obbligatorie per ciascuna selezione del ticket
        for c in candidates:
            if not c.kickoff_time or not c.kickoff_time.strip():
                rejection_reasons.append(
                    f"[BLOCCATO - REGOLA #76: DATA E ORA MANCANTI] {c.match_name} "
                    f"non riporta data e ora della partita. La Regola #76 impone che ogni "
                    f"selezione contenga sempre data e orario d'inizio."
                )

        # Vincolo 1: Max 3-4 selezioni
        if len(candidates) > 4:
            rejection_reasons.append(
                f"[BLOCCATO - PROTOCOLLO CONTINUITÀ] Proposte {len(candidates)} selezioni. "
                f"Il limite assoluto è di massimo 3 o 4 eventi per ticket (stop alle schedine lunghe)."
            )
        elif len(candidates) < 1:
            rejection_reasons.append("[BLOCCATO] Nessuna selezione proposta nel ticket.")

        # Validazione singole selezioni + Invariante BUG 3 (esclusione CROCE/scartate dal prodotto quota)
        for c in candidates:
            rep = self.validate_candidate(c)
            if not rep.passed:
                if not rep.verdict:
                    rep.verdict = "BOCCIATO"
                if not rep.certification_label:
                    rep.certification_label = "BOCCIATO"
                legs_reports.append(rep)
                excluded_legs.append(rep)
                rejection_reasons.append(f"{c.match_name} ({c.market_name}): {rep.rejection_reason}")
                continue

            # BUG 3: Selezione con verdetto negativo (CROCE / edge < 0) esclusa dalla quota totale + FAIL hard
            if rep.verdict == "CROCE" or rep.mathematical_edge < self.NEGATIVE_EDGE_CUTOFF:
                legs_reports.append(rep)
                excluded_legs.append(rep)
                rejection_reasons.append(
                    f"[BLOCCATO - INVARIANTE CROCE / EDGE NEGATIVO] {c.match_name} ({c.market_name}) "
                    f"@ {c.bookmaker_odd:.2f} ha verdetto CROCE (edge {rep.mathematical_edge*100:+.1f}%) "
                    f"ed è esclusa dal prodotto della quota totale. Impossibile certificare il ticket."
                )
                continue

            legs_reports.append(rep)
            approved_reports.append(rep)
            total_odds *= c.bookmaker_odd
            passed_candidates.append(c)

        if not approved_reports:
            total_odds = 0.0

        # Verifica invariante esplicita BUG 3: nessuna selezione negativa/scartata può contribuire a total_odds
        expected_valid_odds = 1.0 if approved_reports else 0.0
        for rep in approved_reports:
            expected_valid_odds *= rep.candidate.bookmaker_odd
        if abs(total_odds - expected_valid_odds) > 1e-9 or any(
            (not r.passed or r.verdict == "CROCE") for r in approved_reports
        ):
            rejection_reasons.append(
                "[BLOCCATO - INVARIANTE QUOTA TOTALE] Rilevata contaminazione della quota totale da selezione esclusa/CROCE."
            )
            total_odds = expected_valid_odds

        joint_probability = self.ticket_joint_probability(passed_candidates) if passed_candidates else None
        if passed_candidates and joint_probability is None:
            rejection_reasons.append(
                "[BLOCCATO - PROBABILITÀ CONGIUNTA] Due o più mercati sulla stessa partita "
                "non sono indipendenti e non sono prezzabili insieme sulla matrice dei punteggi. "
                "Il prodotto delle probabilità singole non è una probabilità del ticket."
            )
        elif passed_candidates and joint_probability <= 0:
            rejection_reasons.append(
                "[BLOCCATO - PROBABILITÀ CONGIUNTA] I mercati sulla stessa partita si escludono: "
                "la probabilità dell'intersezione è zero."
            )

        # Money Management (calcolato esclusivamente sulle selezioni valide approvate)
        rec_stake = self.calculate_recommended_stake(
            current_bankroll,
            total_odds,
            len(passed_candidates),
            estimated_prob=joint_probability if joint_probability and joint_probability > 0 else None,
        )
        chosen_stake = proposed_stake if proposed_stake is not None else rec_stake
        stake_pct = (chosen_stake / max(0.01, current_bankroll)) * 100

        if chosen_stake > (current_bankroll * self.MAX_TICKET_BANKROLL_PCT) and current_bankroll > 20.0:
            rejection_reasons.append(
                f"[BLOCCATO - MONEY MANAGEMENT] Stake proposto di €{chosen_stake:.2f} ({stake_pct:.1f}%) "
                f"supera il limite massimo consentito dell'8% (€{current_bankroll * self.MAX_TICKET_BANKROLL_PCT:.2f})."
            )

        # =====================================================================
        # GATE 8.5: REGOLA #66 - DIVIETO PARACADUTE IN MULTIPLA (Solo Singola Diretta)
        # =====================================================================
        # Un paracadute di copertura non può mai essere una multipla dipendente da 2 o più eventi:
        # se uno solo salta, la copertura fallisce vanificando l'hedging.
        # Deve essere giocato esclusivamente come Singola Secca ad alto moltiplicatore (@ 1.85 - 2.40).
        is_multi_parachute = len(candidates) > 1 and (
            any(c.is_parachute_market for c in candidates)
            or (len(candidates) == 2 and all(("CORNER" in c.market_name.upper() and ("6.5" in c.market_name or "7.5" in c.market_name)) for c in candidates))
        )
        if is_multi_parachute:
            rejection_reasons.append(
                f"[BLOCCATO - REGOLA #66: PARACADUTE IN MULTIPLA VIETATO] Proposto paracadute di copertura composto da {len(candidates)} eventi (@ {total_odds:.2f}). "
                f"Il Paracadute per definizione matematica NON può essere una multipla: combinare due linee (es. due Over 6.5 Corner) espone al rischio "
                f"che un singolo evento manchi di poco (es. Crystal Palace fermatosi a 6 sul 4-0), distruggendo l'intera protezione. "
                f"Il Paracadute DEVE essere giocato come SINGOLA DIRETTA (@ 1.85 - 2.40) calibrata per coprire con la vincita l'importo del ticket principale."
            )

        ticket_passed = (len(rejection_reasons) == 0)
        rounded_total_odds = round(total_odds, 2)
        potential_win = round(chosen_stake * total_odds, 2) if approved_reports else 0.0

        # BUG 4: Etichetta dinamica basata sull'edge reale delle selezioni approvate
        if not ticket_passed or not approved_reports:
            ticket_cert_label = "BOCCIATO"
        elif all(r.mathematical_edge >= self.min_certification_edge for r in approved_reports):
            ticket_cert_label = "CERTIFICATO VALUE (TIER-1)"
        else:
            ticket_cert_label = "LOW-RISK / NO-EDGE"

        del enable_cloud_audit, strict_ai_block

        return TicketValidationReport(
            passed=ticket_passed,
            num_selections=len(candidates),
            total_odds=rounded_total_odds,
            recommended_stake=chosen_stake,
            stake_percentage=round(stake_pct, 1),
            legs_reports=legs_reports,
            rejection_reasons=rejection_reasons,
            cloud_audit=None,
            potential_win=potential_win,
            valid_selections=len(approved_reports),
            excluded_legs=excluded_legs,
            certification_label=ticket_cert_label,
        )
