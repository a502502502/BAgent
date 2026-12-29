"""Test unitari per LiveMomentumSniper radar tattico, RollingDeltaTracker 15' e scripts/live_monitor.py."""

from __future__ import annotations

from scripts.live_monitor import is_perimeter_league, scan_snapshots
from services.football.external.on_demand_ingestor import OnDemandMatchIngestor
from services.live.live_momentum_sniper import (
    MAX_LIVE_STAKE_PCT,
    AlertCooldownRegistry,
    LiveMatchSnapshot,
    LiveMomentumSniper,
    RollingDeltaTracker,
    is_clean_card_league,
)


def test_rolling_delta_tracker_computes_15_min_window():
    tracker = RollingDeltaTracker(window_minutes=15)
    t50 = LiveMatchSnapshot(
        fixture_id="m1", match_name="A vs B", minute=50,
        home_team="A", away_team="B", home_goals=1, away_goals=1,
        home_shots=4, away_shots=3, home_corners=2, away_corners=1,
    )
    t60 = LiveMatchSnapshot(
        fixture_id="m1", match_name="A vs B", minute=60,
        home_team="A", away_team="B", home_goals=1, away_goals=1,
        home_shots=6, away_shots=5, home_corners=3, away_corners=2,
    )
    t75 = LiveMatchSnapshot(
        fixture_id="m1", match_name="A vs B", minute=75,
        home_team="A", away_team="B", home_goals=1, away_goals=1,
        home_shots=11, away_shots=7, home_corners=6, away_corners=3,
    )
    tracker.record_and_enrich(t50)
    assert t50.recent_shots_home is None

    tracker.record_and_enrich(t60)
    assert t60.recent_shots_home == 2
    assert t60.recent_shots_away == 2
    assert t60.recent_corners_home == 1

    # Al 75', la finestra di 15' deve usare il campione del 60' (non del 50')
    tracker.record_and_enrich(t75)
    assert t75.recent_shots_home == 5
    assert t75.recent_shots_away == 2
    assert t75.recent_corners_home == 3
    assert t75.recent_corners_away == 1


def test_siege_and_red_card_triggers_fire_with_asymmetric_markets_and_max_3pct_stake():
    sniper = LiveMomentumSniper()

    siege_snap = LiveMatchSnapshot(
        fixture_id="siege1",
        match_name="Everton vs Manchester City",
        league="Inghilterra: Premier League",
        minute=36,
        home_team="Everton",
        away_team="Manchester City",
        home_goals=1,
        away_goals=0,
        home_shots=3,
        away_shots=12,
        home_shots_on_target=1,
        away_shots_on_target=4,
        home_corners=1,
        away_corners=6,
        xg_home=0.40,
        xg_away=1.30,
        pre_match_favorite="AWAY",
        pre_match_odd_favorite=1.50,
    )
    siege_alerts = sniper.detect_tactical_alerts(siege_snap)
    codes = {a.trigger_code for a in siege_alerts}
    assert "SIEGE_UNDERDOG_LEAD" in codes
    siege = next(a for a in siege_alerts if a.trigger_code == "SIEGE_UNDERDOG_LEAD")
    assert siege.recommended_stake_pct <= MAX_LIVE_STAKE_PCT
    assert any("X2 Live" in m for m in siege.recommended_markets)
    assert any("Corner Manchester City" in m for m in siege.recommended_markets)

    html = siege.format_telegram_html(bankroll_eur=400.0)
    assert "edge" not in html.lower()
    assert "gambe" not in html.lower()
    assert "€" in html

    red_snap = LiveMatchSnapshot(
        fixture_id="red1",
        match_name="Benfica vs Sporting CP",
        league="Portogallo: Liga Portugal",
        minute=52,
        home_team="Benfica",
        away_team="Sporting CP",
        home_goals=1,
        away_goals=1,
        home_shots=10,
        away_shots=6,
        home_shots_on_target=4,
        away_shots_on_target=2,
        home_corners=5,
        away_corners=2,
        home_yellow_cards=2,
        away_yellow_cards=2,
        away_red_cards=1,
        xg_home=1.30,
        xg_away=0.80,
    )
    red_alerts = sniper.detect_tactical_alerts(red_snap)
    assert any(a.trigger_code == "RED_CARD_OPEN_GAME" for a in red_alerts)
    red_alert = next(a for a in red_alerts if a.trigger_code == "RED_CARD_OPEN_GAME")
    assert any("1X Live (Benfica)" in m for m in red_alert.recommended_markets)
    assert red_alert.recommended_stake_pct <= MAX_LIVE_STAKE_PCT


def test_ht_00_xg_anomaly_card_tension_and_early_breakout():
    sniper = LiveMomentumSniper()

    ht_snap = LiveMatchSnapshot(
        fixture_id="ht1", match_name="Ajax vs Feyenoord", league="Olanda: Eredivisie",
        minute=45, home_team="Ajax", away_team="Feyenoord",
        home_goals=0, away_goals=0, home_shots=9, away_shots=6,
        home_shots_on_target=4, away_shots_on_target=2, xg_home=1.05, xg_away=0.60,
    )
    assert any(a.trigger_code == "HT_0_0_HIGH_VOLUME" for a in sniper.detect_tactical_alerts(ht_snap))

    xg_snap = LiveMatchSnapshot(
        fixture_id="xg1", match_name="Inter vs Bologna", league="Italia: Serie A",
        minute=63, home_team="Inter", away_team="Bologna",
        home_goals=0, away_goals=0, home_shots=15, away_shots=4,
        home_shots_on_target=6, away_shots_on_target=1, xg_home=1.85, xg_away=0.35,
    )
    assert any(a.trigger_code == "XG_UNDERPERFORMANCE" for a in sniper.detect_tactical_alerts(xg_snap))

    card_snap = LiveMatchSnapshot(
        fixture_id="card1", match_name="Fenerbahce vs Galatasaray", league="Turchia: Super Lig",
        minute=66, home_team="Fenerbahce", away_team="Galatasaray",
        home_goals=1, away_goals=1, home_yellow_cards=3, away_yellow_cards=2,
        home_fouls=12, away_fouls=11,
    )
    assert any(a.trigger_code == "CARD_TENSION" for a in sniper.detect_tactical_alerts(card_snap))

    early_snap = LiveMatchSnapshot(
        fixture_id="early1", match_name="Lipsia vs Dortmund", league="Germania: Bundesliga",
        minute=22, home_team="Lipsia", away_team="Dortmund",
        home_goals=1, away_goals=0, home_shots=5, away_shots=4,
        home_shots_on_target=2, away_shots_on_target=2,
    )
    assert any(a.trigger_code == "EARLY_BREAKOUT" for a in sniper.detect_tactical_alerts(early_snap))


def test_anti_noise_filters_block_closed_games_suspended_and_nordic_cards():
    sniper = LiveMomentumSniper()

    # 1. Partita chiusa 3-0 al 70' -> 0 alert anche con rosso e tanti tiri
    closed = LiveMatchSnapshot(
        fixture_id="closed1", match_name="Bayern vs Augsburg", league="Germania: Bundesliga",
        minute=70, home_team="Bayern", away_team="Augsburg",
        home_goals=3, away_goals=0, home_shots=20, away_shots=2,
        home_shots_on_target=9, away_shots_on_target=0, home_corners=10, away_corners=1,
        away_red_cards=1, recent_shots_home=7, recent_corners_home=3,
    )
    assert sniper.detect_tactical_alerts(closed) == []

    # 2. Quote sospese -> 0 alert
    suspended = LiveMatchSnapshot(
        fixture_id="susp1", match_name="Ajax vs PSV", league="Olanda: Eredivisie",
        minute=45, home_team="Ajax", away_team="PSV",
        home_goals=0, away_goals=0, home_shots=10, away_shots=8,
        home_shots_on_target=5, away_shots_on_target=3, odds_suspended=True,
    )
    assert sniper.detect_tactical_alerts(suspended) == []

    # 3. Norvegia pulita -> niente CARD_TENSION
    nordic = LiveMatchSnapshot(
        fixture_id="nor1", match_name="Rosenborg vs Molde", league="Norvegia: Eliteserien",
        minute=65, home_team="Rosenborg", away_team="Molde",
        home_goals=1, away_goals=1, home_yellow_cards=3, away_yellow_cards=2,
        home_fouls=12, away_fouls=11,
    )
    assert is_clean_card_league(nordic.league)
    assert not any(a.trigger_code == "CARD_TENSION" for a in sniper.detect_tactical_alerts(nordic))


def test_cooldown_and_perimeter_and_stats_parser():
    tracker = RollingDeltaTracker(window_minutes=15)
    sniper = LiveMomentumSniper()
    cooldown = AlertCooldownRegistry()

    assert is_perimeter_league("Inghilterra: Premier League")
    assert is_perimeter_league("Portogallo: Liga Portugal")
    assert not is_perimeter_league("Inghilterra: Championship")
    assert not is_perimeter_league("UAE: Pro League")
    assert not is_perimeter_league("Italia: Serie A Femminile")

    snap = LiveMatchSnapshot(
        fixture_id="c1", match_name="Ajax vs Feyenoord", league="Olanda: Eredivisie",
        minute=45, home_team="Ajax", away_team="Feyenoord",
        home_goals=0, away_goals=0, home_shots=10, away_shots=6,
        home_shots_on_target=4, away_shots_on_target=2, xg_home=1.20, xg_away=0.65,
    )
    first = scan_snapshots([snap], tracker, sniper, cooldown, {}, {}, all_leagues=False)
    second = scan_snapshots([snap], tracker, sniper, cooldown, {}, {}, all_leagues=False)
    assert len(first) == 1
    assert len(second) == 0  # Cooldown deduplica

    raw_stats = (
        "SE÷Match¬~SD÷SG÷Expected Goals (xG)¬SH÷1.45¬SI÷0.70¬"
        "~SD÷SG÷Total Shots¬SH÷12¬SI÷5¬"
        "~SD÷SG÷Red Cards¬SH÷0¬SI÷1¬"
        "~SD÷SG÷Fouls¬SH÷9¬SI÷14¬"
    )
    parsed = OnDemandMatchIngestor.parse_stats_feed(raw_stats)
    assert parsed["home_red"] == 0 and parsed["away_red"] == 1
    assert parsed["home_fouls"] == 9 and parsed["away_fouls"] == 14
