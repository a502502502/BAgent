"""
tests/test_validation_and_context_fixes_dec01.py — Regression suite per i 5 bug
emersi dal caso `data/ticket_oggi.json` del 2026-12-01:

- BUG 1: Competizione sbagliata (LEAGUE_MISMATCH) in ingest e validatore.
- BUG 2: Narrativa Sixth Sense non ancorata a standings verificate (STANDINGS_FRAMING_MISMATCH).
- BUG 3: Quota totale e vincita potenziale non devono includere selezioni CROCE/scartate.
- BUG 4: Soglia edge configurabile per label dinamiche (CERTIFICATO VALUE vs LOW-RISK / NO-EDGE).
- BUG 5: Date cross-source verification come hard gate (DATE_UNVERIFIED).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from config.settings import CERTIFICATION_MIN_EDGE, NEGATIVE_EDGE_CUTOFF, STAR_EDGE_THRESHOLD
from scripts.strict_validator import format_report, format_ticket_report
from services.betting.strict_ticket_pipeline import MarketCandidate, StrictTicketPipeline
from services.football.context_guards import (
    MatchStandings,
    TeamStanding,
    audit_sixth_sense_narrative,
    build_anchored_sixth_sense,
    sanitize_sixth_sense_summary,
    verify_kickoff_cross_source,
    verify_match_league_integrity,
)
from services.football.sixth_sense.analyzer import SixthSenseAnalyzer
from services.odds.live_odds_service import LiveOddsService

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# BUG 1 — Competizione sbagliata (LEAGUE_MISMATCH)
# ---------------------------------------------------------------------------

def test_bug1_league_mismatch_blocks_coventry_ipswich_labeled_premier_league(caplog):
    team_league_map = {
        "Coventry City": "Championship",
        "Ipswich Town": "Championship",
    }

    with caplog.at_level(logging.WARNING):
        ok, reason = verify_match_league_integrity(
            match_name="Coventry City vs Ipswich Town",
            declared_league="Premier League",
            team_league_map=team_league_map,
        )

    assert not ok
    assert "LEAGUE_MISMATCH" in reason
    assert any("LEAGUE_MISMATCH" in rec.message for rec in caplog.records)

    pipeline = StrictTicketPipeline(team_league_map=team_league_map)
    candidate = MarketCandidate(
        match_name="Coventry City vs Ipswich Town",
        tournament="Premier League",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        market_type="FIRST_HALF",
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale e volumi di tiro.",
    )
    rep = pipeline.validate_candidate(candidate)

    assert not rep.passed
    assert rep.stage_failed == 0
    assert "LEAGUE_MISMATCH" in (rep.rejection_reason or "")
    assert rep.verdict == "BOCCIATO"


def test_bug1_ingest_live_odds_service_discards_league_mismatch(caplog):
    team_league_map = {
        "Coventry City": "Championship",
        "Ipswich Town": "Championship",
        "Arsenal": "Premier League",
        "Chelsea": "Premier League",
    }
    service = LiveOddsService(footystats_key="dummy", team_league_map=team_league_map)

    fake_payload = {
        "data": [
            {
                "home_name": "Coventry City",
                "away_name": "Ipswich Town",
                "competition_name": "Premier League",
                "odds_ft_1": 2.40,
                "odds_ft_x": 3.20,
                "odds_ft_2": 2.90,
            },
            {
                "home_name": "Arsenal",
                "away_name": "Chelsea",
                "competition_name": "Premier League",
                "odds_ft_1": 1.85,
                "odds_ft_x": 3.50,
                "odds_ft_2": 4.10,
            },
        ]
    }

    class _FakeResp:
        status_code = 200
        text = "ok"

        def json(self):
            return fake_payload

    service.session.get = lambda url, timeout=12: _FakeResp()

    with caplog.at_level(logging.WARNING):
        matches = service.get_matches_by_date("2026-12-01")

    assert len(matches) == 1
    assert matches[0]["match"] == "Arsenal vs Chelsea"
    assert any("LEAGUE_MISMATCH" in rec.message for rec in caplog.records)


def test_bug1_cup_competition_allowed_when_domestic_leagues_differ():
    ok, reason = verify_match_league_integrity(
        match_name="Inter vs Genoa",
        declared_league="Coppa Italia",
        team_league_map={"Inter": "Serie A", "Genoa": "Serie A"},
    )
    assert ok
    assert reason == "OK"


# ---------------------------------------------------------------------------
# BUG 2 — Narrativa Sixth Sense ancorata alle standings
# ---------------------------------------------------------------------------

def test_bug2_top_of_table_match_never_gets_salvezza_tag():
    top_standings = MatchStandings(
        home=TeamStanding(team="Coventry City", position=2, points=34, matches_played=17),
        away=TeamStanding(team="Ipswich Town", position=3, points=32, matches_played=17),
        total_teams=24,
    )

    contradictory = (
        "Scontro diretto salvezza a 12 pt (Delta 0) con difese da 24 gol subiti in 12G; "
        "gol attesi già nel 1T."
    )

    ok, reason, violations = audit_sixth_sense_narrative(
        contradictory,
        standings=top_standings,
        match_name="Coventry City vs Ipswich Town",
    )
    assert not ok
    assert "STANDINGS_FRAMING_MISMATCH" in reason
    assert any("salvezza" in v for v in violations)
    assert any("12 pt" in v for v in violations)

    # build_anchored_sixth_sense non deve MAI emettere "salvezza" su un match di alta classifica
    anchored = build_anchored_sixth_sense("Coventry City", "Ipswich Town", standings=top_standings)
    assert "salvezza" not in anchored.lower()
    assert "retrocessione" not in anchored.lower()
    assert "34 pt" in anchored and "32 pt" in anchored

    # sanitize_sixth_sense_summary sostituisce la narrativa allucinata
    sanitized, modified, _ = sanitize_sixth_sense_summary(
        contradictory,
        home="Coventry City",
        away="Ipswich Town",
        standings=top_standings,
    )
    assert modified is True
    assert "salvezza" not in sanitized.lower()

    # Il validatore boccia in Fase 4 la narrativa contraddittoria (su match Tier-1 per isolare Gate 4)
    pipeline = StrictTicketPipeline()
    candidate = MarketCandidate(
        match_name="Arsenal vs Liverpool",
        tournament="Premier League",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        market_type="FIRST_HALF",
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        sixth_sense_analysis=contradictory,
        standings=MatchStandings(
            home=TeamStanding(team="Arsenal", position=2, points=34, matches_played=17),
            away=TeamStanding(team="Liverpool", position=3, points=32, matches_played=17),
            total_teams=20,
        ),
    )
    rep = pipeline.validate_candidate(candidate)
    assert not rep.passed
    assert rep.stage_failed == 4
    assert "STANDINGS_FRAMING_MISMATCH" in (rep.rejection_reason or "")


def test_bug2_missing_standings_forces_neutral_factual_rationale():
    neutral = build_anchored_sixth_sense("Coventry City", "Ipswich Town", standings=None)
    lowered = neutral.lower()
    for forbidden in ("salvezza", "retrocessione", "big match", "promozione", "scudetto"):
        assert forbidden not in lowered

    sanitized, modified, violations = sanitize_sixth_sense_summary(
        "Scontro salvezza decisivo a 12 pt tra due squadre in crisi.",
        home="Coventry City",
        away="Ipswich Town",
        standings=None,
    )
    assert modified is True
    assert violations
    assert "salvezza" not in sanitized.lower()


def test_bug2_sixth_sense_analyzer_sanitizes_hallucinated_llm_summary():
    analyzer = SixthSenseAnalyzer(api_key="dummy")

    fake_llm_json = json.dumps(
        {
            "events": [
                {
                    "team": "both",
                    "event_type": "motivation",
                    "description": "Alta intensità offensiva prevista.",
                    "impact": 0.5,
                    "confidence": 0.7,
                    "source_hint": "BBC",
                }
            ],
            "summary": "Scontro diretto salvezza a 12 pt con entrambe le squadre in zona retrocessione.",
            "overall_confidence": 0.7,
        }
    )

    class _FakeMessages:
        def create(self, **kwargs):
            return SimpleNamespace(content=[SimpleNamespace(text=fake_llm_json)])

    analyzer.client = SimpleNamespace(messages=_FakeMessages())

    top_standings = {
        "home_pos": 2,
        "away_pos": 3,
        "home_pts": 34,
        "away_pts": 32,
        "total_teams": 24,
    }
    analysis = analyzer.analyze(
        news_prompt="Articolo test BBC su Coventry vs Ipswich.",
        home="Coventry City",
        away="Ipswich Town",
        standings=top_standings,
    )
    assert "salvezza" not in analysis.summary.lower()
    assert "retrocessione" not in analysis.summary.lower()


# ---------------------------------------------------------------------------
# BUG 3 — Quota totale esclude selezioni CROCE / scartate + FAIL hard
# ---------------------------------------------------------------------------

def test_bug3_croce_leg_excluded_from_total_odds_and_blocks_certification():
    """
    Regressione esatta del caso 2026-12-01 (isolata su BUG 3):
    - Leg 1 approvata @1.32 (edge +0.4%, OCCHIO)
    - Leg 2 approvata @1.31 (edge +1.3%, OCCHIO)
    - Leg 3 CROCE @1.53 (edge -0.3%, Inter vs Genoa Over 2.5)
    La quota totale deve essere 1.32 * 1.31 = 1.73 (MAI 2.65),
    la terza leg CROCE non tocca totale/vincita potenziale e il ticket fallisce hard.
    """
    pipeline = StrictTicketPipeline()

    leg1 = MarketCandidate(
        match_name="Losanna vs Grasshoppers",
        tournament="Coppa di Svizzera",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.32,
        market_type="FIRST_HALF",
        xg_home=1.82,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 20:30 CET",
        sixth_sense_analysis="Coppa di Svizzera tra due difese aperte; volume offensivo costante.",
    )
    leg2 = MarketCandidate(
        match_name="Stoccarda vs Friburgo",
        tournament="Bundesliga",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        market_type="FIRST_HALF",
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale: ritmo alto nei primi 45 minuti.",
    )
    leg3_croce = MarketCandidate(
        match_name="Inter vs Genoa",
        tournament="Coppa Italia",
        market_name="Over 2.5",
        bookmaker_odd=1.53,
        market_type="OVER_UNDER",
        xg_home=2.29,
        xg_away=1.37,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        sixth_sense_analysis="Coppa Italia a San Siro con turnover mirato ma alto volume offensivo nerazzurro.",
    )

    ticket_rep = pipeline.validate_ticket(
        [leg1, leg2, leg3_croce],
        current_bankroll=37.32,
        proposed_stake=2.0,
    )

    assert ticket_rep.passed is False
    assert ticket_rep.certification_label == "BOCCIATO"
    assert ticket_rep.valid_selections == 2
    assert len(ticket_rep.excluded_legs) == 1
    assert ticket_rep.excluded_legs[0].candidate.match_name == "Inter vs Genoa"
    assert ticket_rep.excluded_legs[0].verdict == "CROCE"
    assert ticket_rep.excluded_legs[0].mathematical_edge < 0.0

    # Invariante quota totale: 1.32 * 1.31 = 1.7292 -> 1.73 (MAI 2.65!)
    assert ticket_rep.total_odds == pytest.approx(1.73, abs=0.01)
    assert ticket_rep.total_odds != pytest.approx(2.65, abs=0.01)
    # Vincita potenziale basata solo sulle 2 selezioni valide (2.0 * 1.7292 = 3.46, MAI 5.30)
    assert ticket_rep.potential_win == pytest.approx(3.46, abs=0.01)
    assert any("INVARIANTE CROCE" in r for r in ticket_rep.rejection_reasons)


# ---------------------------------------------------------------------------
# BUG 4 — Soglia edge configurabile per label dinamiche
# ---------------------------------------------------------------------------

def test_bug4_edge_threshold_prevents_certificato_label_on_noise_edges():
    assert CERTIFICATION_MIN_EDGE == pytest.approx(0.04)
    assert STAR_EDGE_THRESHOLD == pytest.approx(0.05)
    assert NEGATIVE_EDGE_CUTOFF == pytest.approx(0.0)

    pipeline = StrictTicketPipeline()

    # Edge ~ +0.4% e +1.3%: dentro il rumore del modello -> MAI CERTIFICATO/TIER-1/VALUE
    leg1 = MarketCandidate(
        match_name="Losanna vs Grasshoppers",
        tournament="Coppa di Svizzera",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.32,
        market_type="FIRST_HALF",
        xg_home=1.82,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 20:30 CET",
        sixth_sense_analysis="Coppa di Svizzera con ritmo elevato su entrambi i fronti.",
    )
    leg2 = MarketCandidate(
        match_name="Stoccarda vs Friburgo",
        tournament="Bundesliga",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        market_type="FIRST_HALF",
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale con xG elevati.",
    )

    rep1 = pipeline.validate_candidate(leg1)
    rep2 = pipeline.validate_candidate(leg2)

    assert rep1.passed and rep2.passed
    assert 0.0 <= rep1.mathematical_edge < CERTIFICATION_MIN_EDGE
    assert 0.0 <= rep2.mathematical_edge < CERTIFICATION_MIN_EDGE
    assert rep1.certification_label == "LOW-RISK / NO-EDGE"
    assert rep2.certification_label == "LOW-RISK / NO-EDGE"
    for forbidden in ("CERTIFICATO", "TIER-1", "VALUE"):
        assert forbidden not in rep1.certification_label
        assert forbidden not in rep2.certification_label

    ticket_rep = pipeline.validate_ticket([leg1, leg2], current_bankroll=50.0, proposed_stake=2.0)
    assert ticket_rep.passed is True
    assert ticket_rep.total_odds == pytest.approx(1.73, abs=0.01)
    assert ticket_rep.certification_label == "LOW-RISK / NO-EDGE"

    formatted_ticket = format_ticket_report(ticket_rep)
    assert "LOW-RISK / NO-EDGE" in formatted_ticket
    assert "CERTIFICATO ED APPROVATO" not in formatted_ticket
    assert "TIER-1" not in formatted_ticket

    # Soglia configurabile: abbassando la soglia a 1.0%, leg2 (+1.3%) diventa CERTIFICATO VALUE mentre leg1 (+0.4%) resta NO-EDGE
    custom_pipeline = StrictTicketPipeline(min_certification_edge=0.01)
    rep1_custom = custom_pipeline.validate_candidate(leg1)
    rep2_custom = custom_pipeline.validate_candidate(leg2)
    assert rep1_custom.certification_label == "LOW-RISK / NO-EDGE"
    assert rep2_custom.certification_label == "CERTIFICATO VALUE (TIER-1)"

    # Edge reale sopra soglia (+4%): ottiene etichetta CERTIFICATO VALUE (TIER-1)
    value_leg = MarketCandidate(
        match_name="Home FC vs Away FC",
        tournament="Serie A",
        market_name="Over 1.5",
        bookmaker_odd=1.25,
        xg_home=1.8,
        xg_away=1.6,
        home_matches_played=10,
        away_matches_played=10,
        kickoff_time="2026-12-01 20:45 CET",
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale con alto volume di tiri.",
    )
    val_rep = pipeline.validate_candidate(value_leg)
    assert val_rep.mathematical_edge >= CERTIFICATION_MIN_EDGE
    assert val_rep.certification_label == "CERTIFICATO VALUE (TIER-1)"
    assert "CERTIFICATO VALUE (TIER-1)" in format_report(val_rep)


# ---------------------------------------------------------------------------
# BUG 5 — Date verification come hard gate (DATE_UNVERIFIED)
# ---------------------------------------------------------------------------

def test_bug5_ambiguous_date_blocks_with_date_unverified(caplog):
    with caplog.at_level(logging.WARNING):
        ok, reason = verify_kickoff_cross_source(
            match_name="Coventry City vs Ipswich Town",
            primary_kickoff="2026-12-01 21:00 CET",
            secondary_kickoff="2026-12-02 20:45 CET",
        )
    assert not ok
    assert "DATE_UNVERIFIED" in reason
    assert any("DATE_UNVERIFIED" in rec.message for rec in caplog.records)

    # Hard gate su conflitto date cross-source
    pipeline = StrictTicketPipeline()
    ambiguous = MarketCandidate(
        match_name="Coventry City vs Ipswich Town",
        tournament="Premier League",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        market_type="FIRST_HALF",
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        secondary_kickoff_time="2026-12-02 20:45 CET",
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale.",
    )
    rep = pipeline.validate_candidate(ambiguous)
    assert not rep.passed
    assert rep.stage_failed == 0
    assert "DATE_UNVERIFIED" in (rep.rejection_reason or "")

    # Hard gate quando require_verified_date=True e manca fonte indipendente
    strict_date_pipeline = StrictTicketPipeline(require_verified_date=True)
    unconfirmed = MarketCandidate(
        match_name="Stoccarda vs Friburgo",
        tournament="Bundesliga",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        market_type="FIRST_HALF",
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale.",
    )
    rep_unconfirmed = strict_date_pipeline.validate_candidate(unconfirmed)
    assert not rep_unconfirmed.passed
    assert "DATE_UNVERIFIED" in (rep_unconfirmed.rejection_reason or "")

    # Con conferma indipendente coerente il gate passa
    confirmed = MarketCandidate(
        match_name="Stoccarda vs Friburgo",
        tournament="Bundesliga",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        market_type="FIRST_HALF",
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        secondary_kickoff_time="2026-12-01 21:00",
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale.",
    )
    rep_confirmed = strict_date_pipeline.validate_candidate(confirmed)
    assert rep_confirmed.passed is True


# ---------------------------------------------------------------------------
# End-to-End Regression — Caso reale data/ticket_oggi.json (2026-12-01)
# ---------------------------------------------------------------------------

def test_regression_ticket_oggi_20261201_is_no_longer_certified_at_2_65():
    ticket_path = ROOT / "data" / "ticket_oggi.json"
    assert ticket_path.exists(), "data/ticket_oggi.json deve esistere per il test di regressione"

    raw = json.loads(ticket_path.read_text(encoding="utf-8"))
    team_league_map = {
        "Coventry City": "Championship",
        "Ipswich Town": "Championship",
        "Losanna": "Super League Svizzera",
        "Grasshoppers": "Super League Svizzera",
        "Inter": "Serie A",
        "Genoa": "Serie A",
    }
    coventry_real_standings = MatchStandings(
        home=TeamStanding(team="Coventry City", position=2, points=34, matches_played=17),
        away=TeamStanding(team="Ipswich Town", position=3, points=32, matches_played=17),
        total_teams=24,
    )

    candidates = []
    for leg in raw["legs"]:
        is_coventry = "Coventry" in leg["match"]
        candidates.append(
            MarketCandidate(
                match_name=leg["match"],
                tournament=leg["tournament"],
                market_name=leg["market"],
                bookmaker_odd=float(leg["odd"]),
                market_type=leg.get("type", ""),
                xg_home=float(leg["xg_home"]),
                xg_away=float(leg["xg_away"]),
                home_matches_played=12,
                away_matches_played=12,
                kickoff_time=leg["kickoff"],
                secondary_kickoff_time="2026-12-02 20:45 CET" if is_coventry else leg["kickoff"],
                sixth_sense_analysis=leg["sixth_sense"],
                standings=coventry_real_standings if is_coventry else None,
            )
        )

    pipeline = StrictTicketPipeline(
        team_league_map=team_league_map,
        require_verified_date=True,
    )
    report = pipeline.validate_ticket(
        candidates,
        current_bankroll=float(raw["bankroll"]),
        proposed_stake=float(raw["recommended_stake"]),
    )

    # La schedina di oggi NON può più essere certificata @2.65
    assert report.passed is False
    assert report.certification_label == "BOCCIATO"
    assert report.total_odds != pytest.approx(2.65, abs=0.01)
    # Solo Losanna vs Grasshoppers (@1.32) è strutturalmente valida con edge >= 0 (e resta LOW-RISK / NO-EDGE)
    assert report.valid_selections == 1
    assert report.total_odds == pytest.approx(1.32, abs=0.01)
    assert len(report.excluded_legs) == 2

    # Verifica che Inter-Genoa sia bloccata come CROCE e Coventry-Ipswich bloccata sui gate di integrità
    reasons_joined = "\n".join(report.rejection_reasons)
    assert "INVARIANTE CROCE" in reasons_joined
    assert ("DATE_UNVERIFIED" in reasons_joined) or ("LEAGUE_MISMATCH" in reasons_joined)

    # Losanna-Grasshoppers (edge +0.4%) riceve label LOW-RISK / NO-EDGE, mai CERTIFICATO/TIER-1
    losanna_rep = report.legs_reports[0]
    assert losanna_rep.passed is True
    assert losanna_rep.certification_label == "LOW-RISK / NO-EDGE"
