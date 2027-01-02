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
    # XG_UNDERPERFORMANCE disattivato dopo audit 30/12 (trappola portiere in giornata)
    assert not any(a.trigger_code == "XG_UNDERPERFORMANCE" for a in sniper.detect_tactical_alerts(xg_snap))

    # LATE_PRESSURE_15M dopo il 68' deve emettere SOLO Corner (niente Over Gol)
    late_snap = LiveMatchSnapshot(
        fixture_id="late_c", match_name="Newcastle vs Nottingham", league="Inghilterra: Premier League",
        minute=72, home_team="Newcastle", away_team="Nottingham",
        home_goals=2, away_goals=2, home_shots=12, away_shots=14,
        home_shots_on_target=5, away_shots_on_target=6, home_corners=7, away_corners=6,
        recent_shots_home=4, recent_shots_away=3, recent_corners_home=2, recent_corners_away=1,
    )
    late_alerts = [a for a in sniper.detect_tactical_alerts(late_snap) if a.trigger_code == "LATE_PRESSURE_15M"]
    assert len(late_alerts) == 1
    assert all("Corner" in m for m in late_alerts[0].recommended_markets)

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
    early_alerts = [a for a in sniper.detect_tactical_alerts(early_snap) if a.trigger_code == "EARLY_BREAKOUT"]
    assert len(early_alerts) == 1
    assert early_alerts[0].recommended_markets[0] == "Gol (GG)"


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
    assert is_perimeter_league("ENGLAND: Premier League")
    assert is_perimeter_league("Portogallo: Liga Portugal")
    assert is_perimeter_league("SCOTLAND: Premiership")
    assert not is_perimeter_league("UGANDA: Premier League")
    assert not is_perimeter_league("JAMAICA: Premier League")
    assert not is_perimeter_league("PORTUGAL: Liga Portugal 2")
    assert not is_perimeter_league("NORTHERN IRELAND: NIFL Premiership")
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


def test_radar_journal_grading_and_hit_rate(tmp_path):
    from services.live.live_momentum_sniper import LiveRadarAlert
    from services.live.radar_journal import RadarJournal, evaluate_market_outcome

    assert evaluate_market_outcome("Over 2.5 Gol @ 1.65 [NETWIN]", "A", "B", 2, 1) == "WON"
    assert evaluate_market_outcome("Over 2.5 Gol", "A", "B", 1, 1) == "LOST"
    assert evaluate_market_outcome("1X Live (A)", "A", "B", 1, 1) == "WON"
    assert evaluate_market_outcome("X2 Live (B)", "A", "B", 2, 1) == "LOST"
    assert evaluate_market_outcome("MultiGol 1-3 2° Tempo", "A", "B", 2, 1, ht_home_goals=0, ht_away_goals=0) == "WON"
    assert evaluate_market_outcome("Over 9.5 Corner A", "A", "B", 1, 1, home_corners=10, away_corners=3) == "WON"
    assert evaluate_market_outcome("Over 5.5 Cartellini Totali", "A", "B", 1, 1, home_cards=3, away_cards=4) == "WON"

    journal = RadarJournal(journal_path=tmp_path / "journal.json", db_path=None)
    a1 = LiveRadarAlert(
        fixture_id="f1", match_name="Inter vs Milan", league="Serie A", minute=45,
        current_score="0-0", trigger_code="HT_0_0_HIGH_VOLUME", title="0-0 HT",
        urgency="⚡", recommended_markets=["Over 0.5 Gol"], estimated_probability_pct=82.0,
        recommended_stake_pct=0.03, metrics_summary="Tiri 14", rationale="Alto volume",
    )
    a2 = LiveRadarAlert(
        fixture_id="f2", match_name="Roma vs Lazio", league="Serie A", minute=74,
        current_score="1-1", trigger_code="LATE_PRESSURE_15M", title="Pressione",
        urgency="🚨", recommended_markets=["Over 2.5 Gol"], estimated_probability_pct=68.0,
        recommended_stake_pct=0.02, metrics_summary="Delta +6", rationale="Spinta",
    )
    journal.record_alert(a1, "Inter", "Milan", live_odd=1.42)
    journal.record_alert(a2, "Roma", "Lazio", live_odd=1.88)

    settled = journal.settle_finished_matches([
        {"match_id": "f1", "status_code": "3", "home_score": "1", "away_score": "0"},
        {"match_id": "f2", "status_code": "3", "home_score": "1", "away_score": "1"},
    ])
    assert len(settled) == 2
    stats = journal.compute_hit_rate_stats()
    assert stats["won"] == 1 and stats["lost"] == 1 and stats["hit_rate_pct"] == 50.0
    assert stats["by_trigger"]["HT_0_0_HIGH_VOLUME"]["hit_rate_pct"] == 100.0
    assert "HIT RATE REALE" in journal.format_stats_telegram()


def test_ticket_live_guard_hedge_and_dead_match():
    from services.live.ticket_guard import TicketLiveGuard

    guard = TicketLiveGuard()
    tickets = [
        {
            "id": "T_CORE",
            "status": "OPEN",
            "stake_eur": 20.0,
            "total_odd": 4.0,
            "potential_payout": 80.0,
            "selections": [
                {"match": "Inter vs Como", "market": "1X", "status": "WON"},
                {"match": "Benfica vs Sporting CP", "market": "1X", "status": "PENDING"},
            ],
        },
        {
            "id": "T_OVER",
            "status": "OPEN",
            "stake_eur": 10.0,
            "total_odd": 2.5,
            "selections": [
                {"match": "Torino vs Genoa", "market": "Over 2.5 Gol", "status": "PENDING"},
            ],
        },
    ]

    hedge_snap = LiveMatchSnapshot(
        fixture_id="h1", match_name="Benfica vs Sporting CP", league="Liga Portugal",
        minute=78, home_team="Benfica", away_team="Sporting CP", home_goals=2, away_goals=1,
        home_shots=10, away_shots=7,
    )
    hedge_alerts = guard.evaluate_snapshot(hedge_snap, tickets)
    assert len(hedge_alerts) == 1
    assert hedge_alerts[0].trigger_code == "HEDGE_LAST_SELECTION"
    assert any("Break-Even" in m for m in hedge_alerts[0].recommended_markets)
    assert any("Profitto Bilanciato" in m for m in hedge_alerts[0].recommended_markets)

    dead_snap = LiveMatchSnapshot(
        fixture_id="d1", match_name="Torino vs Genoa", league="Serie A",
        minute=63, home_team="Torino", away_team="Genoa", home_goals=0, away_goals=0,
        home_shots=2, away_shots=2, xg_home=0.15, xg_away=0.18,
    )
    dead_alerts = guard.evaluate_snapshot(dead_snap, tickets)
    assert len(dead_alerts) == 1
    assert dead_alerts[0].trigger_code == "DEAD_MATCH_STOP"
    assert dead_alerts[0].recommended_stake_pct == 0.0


def test_netwin_live_odds_parser_and_band_filter():
    from services.live.live_momentum_sniper import LiveRadarAlert
    from services.live.netwin_live_odds import (
        filter_alerts_by_live_odds_band,
        find_match_live_odds,
        parse_xsport_live_payload,
    )

    sample_payload = {
        "avs": [
            {
                "dsl": {"IT": "Ajax - Feyenoord"},
                "scs": [
                    {"cs": 7989, "h": 50, "d": "U/O 0.5", "eqs": [{"ce": 1, "q": 580}, {"ce": 2, "q": 112}]},
                    {"cs": 7989, "h": 150, "d": "U/O 1.5", "eqs": [{"ce": 1, "q": 210}, {"ce": 2, "q": 172}]},
                    {"cs": 4, "h": 0, "d": "DOPPIA CHANCE", "eqs": [{"ce": 1, "q": 148}, {"ce": 3, "q": 165}]},
                ],
            }
        ]
    }
    book = parse_xsport_live_payload(sample_payload)
    odds = find_match_live_odds("Ajax", "Feyenoord", book)
    assert odds is not None
    assert odds.markets["Over 0.5 Gol"] == 1.12
    assert odds.markets["Over 1.5 Gol"] == 1.72

    alert_junk_only = LiveRadarAlert(
        fixture_id="a1", match_name="Ajax vs Feyenoord", league="Eredivisie", minute=45,
        current_score="0-0", trigger_code="HT_0_0_HIGH_VOLUME", title="HT", urgency="⚡",
        recommended_markets=["Over 0.5 Gol"], estimated_probability_pct=85.0,
        recommended_stake_pct=0.03, metrics_summary="x", rationale="y",
    )
    kept_junk, _ = filter_alerts_by_live_odds_band([alert_junk_only], odds, min_odd=1.35, max_odd=2.10)
    assert kept_junk == []  # 1.12 sotto 1.35 -> scartato!

    alert_mixed = LiveRadarAlert(
        fixture_id="a2", match_name="Ajax vs Feyenoord", league="Eredivisie", minute=45,
        current_score="0-0", trigger_code="HT_0_0_HIGH_VOLUME", title="HT", urgency="⚡",
        recommended_markets=["Over 0.5 Gol", "Over 1.5 Gol"], estimated_probability_pct=80.0,
        recommended_stake_pct=0.03, metrics_summary="x", rationale="y",
    )
    kept_ok, odd_map = filter_alerts_by_live_odds_band([alert_mixed], odds, min_odd=1.35, max_odd=2.10)
    assert len(kept_ok) == 1
    assert "@ 1.72 [NETWIN]" in kept_ok[0].recommended_markets[0]
    assert list(odd_map.values())[0] == 1.72


def test_telegram_commands_warmup_and_dashboard_http(tmp_path):
    import json
    import urllib.request
    from services.live.radar_dashboard import start_dashboard_server
    from services.live.radar_journal import RadarJournal
    from services.live.telegram_radar_bot import (
        RadarRuntimeState,
        TelegramRadarCommander,
        compute_warmup_signals,
    )

    journal = RadarJournal(journal_path=tmp_path / "j.json", db_path=None)
    snap = LiveMatchSnapshot(
        fixture_id="w1", match_name="Arsenal vs Chelsea", league="Inghilterra: Premier League",
        minute=38, home_team="Arsenal", away_team="Chelsea", home_goals=0, away_goals=0,
        home_shots=6, away_shots=4, home_shots_on_target=3, away_shots_on_target=1,
        home_corners=4, away_corners=2, xg_home=0.85, xg_away=0.40,
    )
    warmups = compute_warmup_signals([snap])
    assert len(warmups) == 1 and warmups[0]["match_name"] == "Arsenal vs Chelsea"

    state = RadarRuntimeState(
        bankroll_eur=250.0,
        live_in_scope=[snap],
        warmup_signals=warmups,
        total_live_flashscore=5,
        netwin_status="test OK",
    )
    cmd = TelegramRadarCommander("", "", offset_path=tmp_path / "off.json")
    assert "STATO" in cmd.handle_command("/status", state, journal)
    assert "Arsenal vs Chelsea" in cmd.handle_command("/live", state, journal)
    assert "HIT RATE" in cmd.handle_command("/stats", state, journal)
    cmd.handle_command("/mute", state, journal)
    assert state.muted is True
    cmd.handle_command("/unmute", state, journal)
    assert state.muted is False
    cmd.handle_command("/all", state, journal)
    assert state.all_leagues is True
    cmd.handle_command("/perimeter", state, journal)
    assert state.all_leagues is False
    cmd.handle_command("/bankroll 500", state, journal)
    assert state.bankroll_eur == 500.0

    # Avvia dashboard su porta effimera (0) e verifica GET /, GET /api/state e POST /api/control
    srv = start_dashboard_server(state, journal, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
            html = r.read().decode("utf-8")
            assert "BAgent Live Radar v2" in html
            assert 'role="region"' in html
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as r:
            api = json.loads(r.read().decode("utf-8"))
            assert api["bankroll_eur"] == 500.0
            assert len(api["live_matches"]) == 1
            assert len(api["warmup_signals"]) == 1
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/control",
            data=json.dumps({"muted": True, "bankroll_eur": 350}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            ctrl = json.loads(r.read().decode("utf-8"))
            assert ctrl["ok"] is True and ctrl["muted"] is True
            assert state.muted is True and state.bankroll_eur == 350.0
    finally:
        srv.shutdown()


def test_dashboard_basic_auth_protection(tmp_path):
    import base64
    import urllib.error
    import urllib.request
    import pytest
    from services.live.radar_dashboard import start_dashboard_server
    from services.live.radar_journal import RadarJournal
    from services.live.telegram_radar_bot import RadarRuntimeState

    journal = RadarJournal(journal_path=tmp_path / "j_auth.json", db_path=None)
    state = RadarRuntimeState(bankroll_eur=200.0)
    srv = start_dashboard_server(
        state, journal, host="127.0.0.1", port=0, auth_user="admin", auth_pass="s3cr3t"
    )
    port = srv.server_address[1]
    try:
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5)
        assert exc_info.value.code == 401

        token = base64.b64encode(b"admin:s3cr3t").decode("ascii")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/state",
            headers={"Authorization": f"Basic {token}"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 200
    finally:
        srv.shutdown()


def test_netwin_get_menu_live_generale_batch_parser():
    from services.live.netwin_live_odds import parse_xsport_live_payload

    payload = {
        "sps": [
            {
                "id": 1,
                "dsl": {"IT": "CALCIO"},
                "cts": [
                    {
                        "dsl": {"IT": "INGHILTERRA"},
                        "tns": [
                            {
                                "dsl": {"IT": "Premier League"},
                                "el": [
                                    {
                                        "p": 36532,
                                        "a": 422,
                                        "bid": 77314086,
                                        "ts": "20261230 20:30:00",
                                        "dsl": {"IT": "Fulham - Arsenal"},
                                        "lv": True,
                                        "scs": [
                                            {
                                                "cs": 7989,
                                                "h": 250,
                                                "d": "U/O 2.5",
                                                "eqs": [
                                                    {"ce": 1, "q": 205, "dsl": {"IT": "UNDER"}},
                                                    {"ce": 2, "q": 172, "dsl": {"IT": "OVER"}},
                                                ],
                                            },
                                            {
                                                "cs": 15,
                                                "h": 0,
                                                "d": "DOPPIA CHANCE",
                                                "eqs": [
                                                    {"ce": 1, "q": 245, "dsl": {"IT": "1X"}},
                                                    {"ce": 3, "q": 135, "dsl": {"IT": "X2"}},
                                                ],
                                            },
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
            {
                "id": 5,
                "dsl": {"IT": "TENNIS"},
                "cts": [
                    {
                        "tns": [
                            {
                                "el": [
                                    {
                                        "dsl": {"IT": "Sinner - Alcaraz"},
                                        "scs": [{"cs": 3, "h": 0, "d": "1X2", "eqs": [{"ce": 1, "q": 180}]}],
                                    }
                                ]
                            }
                        ]
                    }
                ],
            },
        ]
    }
    book = parse_xsport_live_payload(payload)
    assert len(book) == 1
    entry = next(iter(book.values()))
    assert entry.home_team == "Fulham" and entry.away_team == "Arsenal"
    assert entry.suspended is False
    assert entry.markets["Over 2.5 Gol"] == 1.72
    assert entry.markets["X2 Live"] == 1.35
    assert "Over 2.5 Gol" in entry.selections
    meta = entry.selections["Over 2.5 Gol"]
    assert meta.pal == 36532 and meta.avv == 422 and meta.cs == 7989 and meta.h == 250 and meta.ce == 2


def test_live_booking_payload_and_anti_duplicate_filters():
    from services.live.live_momentum_sniper import AlertCooldownRegistry, LiveRadarAlert
    from services.live.netwin_live_odds import NetwinLiveSelectionMeta, build_live_reserve_payload

    meta = NetwinLiveSelectionMeta(
        pal=36532, avv=422, bid=77314086, cid=2, tid=17, tourn_name="Premier League",
        desc_event="Fulham - Arsenal", ts="20261230 20:30:00", alias="", is_live=True,
        cs=7989, h=250, ce=2, odd_int=172, desc_bet="U/O 2.5", desc_draw="OVER",
    )
    pl = build_live_reserve_payload(meta, stake_eur=6.0)
    assert pl["selections"][0]["isLive"] is True
    assert pl["selections"][0]["pal"] == 36532
    assert pl["selections"][0]["bets"][0]["odd"] == "172"
    assert pl["amountMulti"] == 600
    assert pl["oddVariation"] == "ALL"

    # Anti-doppione per famiglia (2 trigger gol sulla stessa partita entro 20' -> 2° bloccato, cartellini ammesso)
    reg = AlertCooldownRegistry(family_cooldown_minutes=20)
    a_xg = LiveRadarAlert(
        fixture_id="m1", match_name="Hibernian vs St. Mirren", league="Premiership",
        minute=66, current_score="1-0", trigger_code="XG_UNDERPERFORMANCE", title="xG",
        urgency="⚡", recommended_markets=["Over 1.5 Gol"], estimated_probability_pct=74.0,
        recommended_stake_pct=0.03, metrics_summary="x", rationale="y", booking_code="NW998877", booking_odd=1.65,
    )
    a_late = LiveRadarAlert(
        fixture_id="m1", match_name="Hibernian vs St. Mirren", league="Premiership",
        minute=68, current_score="1-0", trigger_code="LATE_PRESSURE_15M", title="Late",
        urgency="🔥", recommended_markets=["Over 1.5 Gol"], estimated_probability_pct=83.0,
        recommended_stake_pct=0.03, metrics_summary="x", rationale="y",
    )
    a_cards = LiveRadarAlert(
        fixture_id="m1", match_name="Hibernian vs St. Mirren", league="Premiership",
        minute=70, current_score="1-0", trigger_code="CARD_TENSION", title="Cards",
        urgency="🟨", recommended_markets=["Over 5.5 Cartellini"], estimated_probability_pct=78.0,
        recommended_stake_pct=0.02, metrics_summary="x", rationale="y",
    )
    assert len(reg.filter_new([a_xg])) == 1
    assert len(reg.filter_new([a_late])) == 0  # Bloccato: stesso match, stessa famiglia GOALS entro 20'
    assert len(reg.filter_new([a_cards])) == 1  # Ammesso: famiglia CARDS distinta
    html = a_xg.format_telegram_html(bankroll_eur=200.0)
    assert "CODICE NETWIN" in html and "NW998877" in html


def test_live_double_pairer_5min_window_and_multi_payload():
    from services.live.live_momentum_sniper import LiveRadarAlert
    from services.live.netwin_live_odds import (
        LiveDoublePairer,
        NetwinLiveMatchOdds,
        NetwinLiveSelectionMeta,
        build_live_multi_reserve_payload,
        _norm,
    )

    m1 = NetwinLiveSelectionMeta(
        pal=36531, avv=101, bid=1, cid=2, tid=17, tourn_name="Premier League",
        desc_event="Coventry - Brentford", ts="20261230 20:30:00", alias="", is_live=True,
        cs=18, h=0, ce=1, odd_int=157, desc_bet="GG/NG", desc_draw="GG",
    )
    m2 = NetwinLiveSelectionMeta(
        pal=36531, avv=202, bid=2, cid=9, tid=55, tourn_name="Premiership",
        desc_event="Dundee Utd - Celtic", ts="20261230 20:45:00", alias="", is_live=True,
        cs=18, h=0, ce=1, odd_int=160, desc_bet="GG/NG", desc_draw="GG",
    )

    pl = build_live_multi_reserve_payload([m1, m2], stake_eur=4.0)
    assert pl["totalDraws"] == 2
    assert pl["selectedContainer"] == "multibets"
    assert pl["totalOdd"] == "2.51"
    assert pl["amountMulti"] == 400
    assert len(pl["selections"]) == 2

    live_book = {
        _norm("Coventry vs Brentford"): NetwinLiveMatchOdds(
            match_name="Coventry vs Brentford", home_team="Coventry", away_team="Brentford",
            markets={"Gol (GG)": 1.57}, selections={"Gol (GG)": m1},
        ),
        _norm("Dundee Utd vs Celtic"): NetwinLiveMatchOdds(
            match_name="Dundee Utd vs Celtic", home_team="Dundee Utd", away_team="Celtic",
            markets={"Gol (GG)": 1.60}, selections={"Gol (GG)": m2},
        ),
    }

    a1 = LiveRadarAlert(
        fixture_id="f1", match_name="Coventry vs Brentford", league="Premier League",
        minute=22, current_score="0-1", trigger_code="EARLY_BREAKOUT", title="Gol",
        urgency="⚡", recommended_markets=["Gol (GG) @ 1.57 [NETWIN]"], estimated_probability_pct=85.0,
        recommended_stake_pct=0.03, metrics_summary="x", rationale="y",
    )
    a2 = LiveRadarAlert(
        fixture_id="f2", match_name="Dundee Utd vs Celtic", league="Premiership",
        minute=25, current_score="0-1", trigger_code="EARLY_BREAKOUT", title="Gol",
        urgency="⚡", recommended_markets=["Gol (GG) @ 1.60 [NETWIN]"], estimated_probability_pct=84.0,
        recommended_stake_pct=0.03, metrics_summary="x", rationale="y",
    )

    pairer = LiveDoublePairer(window_sec=300)
    assert pairer.register_and_pair(
        a1, "Coventry", "Brentford", "Gol (GG)", "Gol (GG)", m1, live_book, auto_book=False, now_ts=1000.0
    ) is None
    dbl = pairer.register_and_pair(
        a2, "Dundee Utd", "Celtic", "Gol (GG)", "Gol (GG)", m2, live_book, auto_book=False, now_ts=1120.0
    )
    assert dbl is not None
    assert dbl.trigger_code == "LIVE_DOUBLE_PAIR"
    assert dbl.booking_odd == 2.51
    assert dbl.recommended_stake_pct == 0.02
    assert "Coventry vs Brentford" in dbl.match_name and "Dundee Utd vs Celtic" in dbl.match_name
    # Non ri-emette la stessa coppia due volte
    assert pairer.register_and_pair(
        a2, "Dundee Utd", "Celtic", "Gol (GG)", "Gol (GG)", m2, live_book, auto_book=False, now_ts=1150.0
    ) is None


def test_journal_pnl_roi_and_archive_reset(tmp_path):
    from services.live.live_momentum_sniper import LiveRadarAlert
    from services.live.radar_journal import RadarJournal

    jpath = tmp_path / "journal.json"
    journal = RadarJournal(journal_path=jpath, db_path=None)

    a1 = LiveRadarAlert(
        fixture_id="p1", match_name="Milan vs Torino", league="Serie A", minute=25,
        current_score="1-0", trigger_code="EARLY_BREAKOUT", title="Gol Precoce",
        urgency="⚡", recommended_markets=["Gol (GG)"], estimated_probability_pct=82.0,
        recommended_stake_pct=0.03, metrics_summary="x", rationale="y",
        booking_code="NW111", booking_odd=1.80,
    )
    a2 = LiveRadarAlert(
        fixture_id="p2", match_name="Inter vs Genoa", league="Serie A", minute=45,
        current_score="0-0", trigger_code="HT_0_0_HIGH_VOLUME", title="0-0 HT",
        urgency="⚡", recommended_markets=["Over 1.5 Gol"], estimated_probability_pct=78.0,
        recommended_stake_pct=0.02, metrics_summary="x", rationale="y",
    )
    journal.record_alert(a1, "Milan", "Torino", live_odd=1.80)
    journal.record_alert(a2, "Inter", "Genoa", live_odd=1.75)

    journal.settle_finished_matches([
        {"match_id": "p1", "status_code": "3", "home_score": "2", "away_score": "1"},
        {"match_id": "p2", "status_code": "3", "home_score": "1", "away_score": "0"},
    ])
    # Con bankroll 200: a1 stake=6€ @1.80 -> +4.80€, a2 stake=4€ LOST -> -4.00€ => P&L +0.80€ su 10€ (ROI +8.0%)
    stats = journal.compute_hit_rate_stats(bankroll_eur=200.0)
    assert stats["won"] == 1 and stats["lost"] == 1
    assert stats["total_staked_eur"] == 10.0
    assert stats["pnl_eur"] == 0.8
    assert stats["roi_pct"] == 8.0

    res = journal.archive_and_reset()
    assert res["archived_count"] == 2
    assert res["archived_to"].startswith("live_radar_")
    assert (tmp_path / "archive" / res["archived_to"]).exists()
    assert len(journal.records) == 0


def test_dashboard_v2_controls_book_and_reset_api(tmp_path):
    import json
    import urllib.error
    import urllib.request
    from services.live.netwin_live_odds import NetwinLiveMatchOdds, NetwinLiveSelectionMeta, _norm
    from services.live.radar_dashboard import start_dashboard_server
    from services.live.radar_journal import RadarJournal
    from services.live.telegram_radar_bot import RadarRuntimeState

    m1 = NetwinLiveSelectionMeta(
        pal=36531, avv=101, bid=1, cid=2, tid=17, tourn_name="Premier League",
        desc_event="Arsenal - Chelsea", ts="20261231 15:00:00", alias="", is_live=True,
        cs=18, h=0, ce=1, odd_int=165, desc_bet="GG/NG", desc_draw="GG",
    )
    m2 = NetwinLiveSelectionMeta(
        pal=36531, avv=202, bid=2, cid=2, tid=17, tourn_name="Premier League",
        desc_event="Liverpool - Everton", ts="20261231 15:00:00", alias="", is_live=True,
        cs=7989, h=250, ce=2, odd_int=175, desc_bet="U/O 2.5", desc_draw="OVER",
    )
    k1 = _norm("Arsenal vs Chelsea")
    k2 = _norm("Liverpool vs Everton")
    live_book = {
        k1: NetwinLiveMatchOdds(
            match_name="Arsenal vs Chelsea", home_team="Arsenal", away_team="Chelsea",
            markets={"1": 1.40, "Gol (GG)": 1.65, "Over 2.5 Gol": 1.85},
            selections={"Gol (GG)": m1},
        ),
        k2: NetwinLiveMatchOdds(
            match_name="Liverpool vs Everton", home_team="Liverpool", away_team="Everton",
            markets={"Over 2.5 Gol": 1.75},
            selections={"Over 2.5 Gol": m2},
        ),
    }

    s1 = LiveMatchSnapshot(
        fixture_id="m1", match_name="Arsenal vs Chelsea", league="ENGLAND: Premier League",
        minute=32, home_team="Arsenal", away_team="Chelsea", home_goals=1, away_goals=0,
        home_shots=8, away_shots=5, home_corners=4, away_corners=2, xg_home=1.1, xg_away=0.6,
        recent_shots_home=4, recent_shots_away=2,
    )
    s2 = LiveMatchSnapshot(
        fixture_id="m2", match_name="Liverpool vs Everton", league="ENGLAND: Premier League",
        minute=41, home_team="Liverpool", away_team="Everton", home_goals=1, away_goals=1,
        home_shots=10, away_shots=6, home_corners=6, away_corners=3, xg_home=1.4, xg_away=0.8,
        recent_shots_home=3, recent_shots_away=1,
    )

    journal = RadarJournal(journal_path=tmp_path / "j2.json", db_path=None)
    state = RadarRuntimeState(
        bankroll_eur=200.0,
        live_in_scope=[s1, s2],
        total_live_flashscore=2,
        netwin_status="Netwin live OK (2 gare)",
        live_odds_book=live_book,
    )

    booked_calls = []

    def fake_book(metas, stake_eur=4.0):
        booked_calls.append((len(metas), stake_eur))
        tot = 1.0
        for m in metas:
            tot *= m.odd_float
        return ("NW-TEST-999", round(tot, 2), "OK mock")

    srv = start_dashboard_server(state, journal, host="127.0.0.1", port=0, book_fn=fake_book)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        # 1. HTML contiene i nuovi componenti (dialog nativo, sortable table, betslip, suono)
        with urllib.request.urlopen(f"{base}/", timeout=5) as r:
            html = r.read().decode("utf-8")
            assert '<dialog id="resetDialog"' in html
            assert 'command="--sort"' in html
            assert 'aria-sort="descending"' in html
            assert 'id="betslipBar"' in html
            assert 'id="btnSound"' in html

        # 2. GET /api/state include quote Netwin (escludendo 1X2 secco "1") e campi nuovi
        with urllib.request.urlopen(f"{base}/api/state", timeout=5) as r:
            st = json.loads(r.read().decode("utf-8"))
            assert st["min_prob_pct"] == 70.0
            assert st["auto_book"] is True
            assert st["live_double_enabled"] is True
            assert "pnl_eur" in st["stats"] and "roi_pct" in st["stats"]
            m_ars = next(x for x in st["live_matches"] if x["fixture_id"] == "m1")
            mkt_keys = [x["key"] for x in m_ars["netwin_markets"]]
            assert "Gol (GG)" in mkt_keys
            assert "1" not in mkt_keys  # Regola #82: niente 1X2 secco

        # 3. POST /api/control aggiorna tutti i controlli live
        req_ctrl = urllib.request.Request(
            f"{base}/api/control",
            data=json.dumps({
                "min_odd": 1.60, "max_odd": 2.40, "min_prob_pct": 75,
                "auto_book": False, "live_double_enabled": False, "bankroll_eur": 300,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_ctrl, timeout=5) as r:
            c_res = json.loads(r.read().decode("utf-8"))
            assert c_res["ok"] is True
            assert state.min_odd == 1.60 and state.max_odd == 2.40
            assert state.min_prob_pct == 75.0
            assert state.auto_book is False and state.live_double_enabled is False
            assert state.bankroll_eur == 300.0

        # 4. POST /api/book su Doppia Live (2 partite distinte) -> successo
        req_book = urllib.request.Request(
            f"{base}/api/book",
            data=json.dumps({
                "items": [
                    {"match_key": k1, "market_key": "Gol (GG)"},
                    {"match_key": k2, "market_key": "Over 2.5 Gol"},
                ],
                "stake_eur": 5.0,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_book, timeout=5) as r:
            b_res = json.loads(r.read().decode("utf-8"))
            assert b_res["ok"] is True
            assert b_res["code"] == "NW-TEST-999"
            assert b_res["total_odd"] == 2.89
            assert booked_calls[-1] == (2, 5.0)

        # 5. POST /api/book rifiuta 2 selezioni dalla stessa partita (HTTP 400)
        req_dup = urllib.request.Request(
            f"{base}/api/book",
            data=json.dumps({
                "items": [
                    {"match_key": k1, "market_key": "Gol (GG)"},
                    {"match_key": k1, "market_key": "Gol (GG)"},
                ],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req_dup, timeout=5)
            assert False, "Doveva rifiutare selezioni duplicate sulla stessa partita"
        except urllib.error.HTTPError as he:
            assert he.code == 400

        # 6. POST /api/reset-journal funziona
        req_rst = urllib.request.Request(f"{base}/api/reset-journal", data=b"{}", method="POST")
        with urllib.request.urlopen(req_rst, timeout=5) as r:
            r_res = json.loads(r.read().decode("utf-8"))
            assert r_res["ok"] is True
    finally:
        srv.shutdown()


def test_upcoming_queue_extraction_and_dashboard_filtering(tmp_path):
    import time
    from scripts.live_monitor import _extract_upcoming_queue
    from services.live.radar_dashboard import DASHBOARD_HTML, build_dashboard_state_payload
    from services.live.radar_journal import RadarJournal
    from services.live.telegram_radar_bot import RadarRuntimeState

    now_ts = int(time.time())
    today_rows = [
        {
            "match_id": "u_extra", "league": "SAUDI ARABIA: Saudi Professional League",
            "home": "Al Hilal", "away": "Al Ittihad", "status_code": "1",
            "kickoff_ts": now_ts + 3600,
        },
        {
            "match_id": "u_past", "league": "ENGLAND: Premier League",
            "home": "Old", "away": "Match", "status_code": "1",
            "kickoff_ts": now_ts - 3600,
        },
    ]
    tomorrow_rows = [
        {
            "match_id": "u_tier1", "league": "ENGLAND: Premier League",
            "home": "Leeds", "away": "Everton", "status_code": "1",
            "kickoff_ts": now_ts + 86400,
        },
    ]

    queue, total_up = _extract_upcoming_queue(today_rows, tomorrow_rows, now_ts=now_ts)
    assert total_up == 2
    assert len(queue) == 2
    assert queue[0]["fixture_id"] == "u_extra" and queue[0]["in_perimeter"] is False
    assert queue[1]["fixture_id"] == "u_tier1" and queue[1]["in_perimeter"] is True
    assert "/" in queue[1]["kickoff_time"] and ":" in queue[1]["kickoff_time"]  # Regola #76: data + ora

    journal = RadarJournal(journal_path=tmp_path / "ju.json", db_path=None)
    state = RadarRuntimeState(
        all_leagues=False,
        upcoming_queue=queue,
        total_upcoming_flashscore=total_up,
    )
    pl_perim = build_dashboard_state_payload(state, journal)
    assert len(pl_perim["upcoming_matches"]) == 1
    assert pl_perim["upcoming_matches"][0]["match_name"] == "Leeds vs Everton"
    assert pl_perim["total_upcoming_flashscore"] == 2

    # Switch istantaneo a Tutte le Leghe
    state.all_leagues = True
    pl_all = build_dashboard_state_payload(state, journal)
    assert len(pl_all["upcoming_matches"]) == 2
    assert 'id="upcomingSection"' in DASHBOARD_HTML


def test_telegram_interactive_menu_callbacks_and_coda(tmp_path):
    import time
    from services.live.radar_journal import RadarJournal
    from services.live.telegram_radar_bot import RadarRuntimeState, TelegramRadarCommander

    now_ts = int(time.time())
    journal = RadarJournal(journal_path=tmp_path / "jtg.json", db_path=None)
    state = RadarRuntimeState(
        bankroll_eur=200.0,
        upcoming_queue=[
            {
                "fixture_id": "q1",
                "match_name": "Leeds vs Everton",
                "league": "ENGLAND: Premier League",
                "in_perimeter": True,
                "kickoff_ts": now_ts + 7200,
                "kickoff_time": "01/01/2027 21:00 CET",
                "minutes_to_kickoff": 120,
            }
        ],
        total_upcoming_flashscore=1,
    )
    cmd = TelegramRadarCommander("", "", offset_path=tmp_path / "off_menu.json")

    # Menu commands & tastiere
    assert any(c["command"] == "menu" for c in cmd.BOT_COMMANDS)
    assert any(c["command"] == "coda" for c in cmd.BOT_COMMANDS)
    rk = cmd.build_reply_keyboard()
    assert rk["resize_keyboard"] is True and rk["is_persistent"] is True
    ik = cmd.build_inline_menu(state)
    assert len(ik["inline_keyboard"]) == 4

    # Nuovi comandi /menu, /coda, /autobook, /doppia
    assert "MENU RAPIDO" in cmd.handle_command("/menu", state, journal)
    coda_txt = cmd.handle_command("/coda", state, journal)
    assert "Leeds vs Everton" in coda_txt and "01/01/2027 21:00 CET" in coda_txt
    cmd.handle_command("/autobook", state, journal)
    assert state.auto_book is False
    cmd.handle_command("/doppia", state, journal)
    assert state.live_double_enabled is False

    # Callback inline toggles
    html1, toast1, edit1 = cmd.handle_callback_data("cb:toggle_mute", state, journal)
    assert state.muted is True and edit1 is True and "silenziati" in toast1.lower()
    html2, _, _ = cmd.handle_callback_data("cb:toggle_autobook", state, journal)
    assert state.auto_book is True and "Auto-Book: <b>ON</b>" in html2
    html3, _, _ = cmd.handle_callback_data("cb:toggle_double", state, journal)
    assert state.live_double_enabled is True
    html4, _, _ = cmd.handle_callback_data("cb:coda", state, journal)
    assert "Leeds vs Everton" in html4


def test_flashscore_incidents_parser_and_telegram_giocatori(tmp_path):
    from services.football.external.sources.flashscore_live import FlashscoreLiveEngine
    from services.live.radar_dashboard import build_dashboard_state_payload
    from services.live.radar_journal import RadarJournal
    from services.live.telegram_radar_bot import RadarRuntimeState, TelegramRadarCommander

    raw_sui = (
        "AC÷1st Half¬IG÷1¬IH÷0¬~"
        "IIIX÷x1¬IAX÷2¬IBX÷15'¬IEX÷362¬IFX÷Vergos N.¬IKX÷Goal Disallowed¬~"
        "III÷g1¬IA÷1¬IB÷24'¬IE÷3¬IF÷Longstaff S.¬IK÷Goal¬IM÷p1¬IE÷8¬IF÷Tanaka A.¬IK÷Assistance¬~"
        "III÷y1¬IA÷2¬IB÷46'¬IE÷1¬IF÷Mykolenko V.¬IK÷Yellow Card¬IM÷p2¬IL÷Foul¬~"
        "III÷y2¬IA÷1¬IB÷60'¬IE÷1¬IF÷Bogle J.¬IK÷Yellow Card¬IM÷p3¬IL÷Foul¬~"
        "III÷s1¬IA÷1¬IB÷75'¬IE÷6¬IF÷Bogle J.¬IK÷Substitution - Out¬IM÷p3¬IL÷Injury¬IE÷7¬IF÷Nmecha L.¬IK÷Substitution - In¬~"
        "MIT÷REF¬MIV÷Hallam F.¬MIT÷VEN¬MIV÷Elland Road¬"
    )
    inc = FlashscoreLiveEngine.parse_match_incidents(raw_sui)
    assert inc["referee"] == "Hallam F."
    assert len(inc["scorers"]) == 1
    assert inc["scorers"][0]["player"] == "Longstaff S." and inc["scorers"][0]["assist"] == "Tanaka A."
    # Bogle J. ammonito ma poi sostituito -> solo Mykolenko V. rimane tra gli ammoniti in campo
    assert len(inc["yellow_cards"]) == 2
    assert len(inc["booked_on_pitch"]) == 1
    assert inc["booked_on_pitch"][0]["player"] == "Mykolenko V."
    assert len(inc["injuries"]) == 1 and inc["injuries"][0]["out"] == "Bogle J."

    snap = LiveMatchSnapshot(
        fixture_id="g_test", match_name="Leeds vs Everton", league="ENGLAND: Premier League",
        minute=78, home_team="Leeds", away_team="Everton", home_goals=1, away_goals=0,
        incidents=inc,
    )
    journal = RadarJournal(journal_path=tmp_path / "jg.json", db_path=None)
    state = RadarRuntimeState(live_in_scope=[snap])
    pl = build_dashboard_state_payload(state, journal)
    assert pl["live_matches"][0]["incidents"]["referee"] == "Hallam F."
    assert pl["live_matches"][0]["incidents"]["booked_on_pitch"][0]["player"] == "Mykolenko V."

    cmd = TelegramRadarCommander("", "", offset_path=tmp_path / "off_g.json")
    out = cmd.handle_command("/giocatori", state, journal)
    assert "Hallam F." in out
    assert "Longstaff S." in out
    assert "Mykolenko V." in out
    assert "Bogle J." in out  # compare negli infortuni
    html_cb, _, _ = cmd.handle_callback_data("cb:giocatori", state, journal)
    assert "Mykolenko V." in html_cb


def test_second_tier_blocked_and_3day_queue():
    import time
    from scripts.live_monitor import _extract_upcoming_queue, is_perimeter_league

    blocked_samples = [
        "SPAIN: LaLiga2",
        "ITALY: Serie B",
        "ENGLAND: Championship",
        "FRANCE: Ligue 2",
        "GERMANY: 2. Bundesliga",
        "PORTUGAL: Liga Portugal 2",
        "NETHERLANDS: Eerste Divisie",
        "BELGIUM: Challenger Pro League",
        "TURKEY: 1. Lig",
        "GREECE: Super League 2",
        "SCOTLAND: Championship",
        "ENGLAND: League One",
        "ENGLAND: FA Trophy",
    ]
    for lg in blocked_samples:
        assert is_perimeter_league(lg) is False, f"Seconda categoria NON bloccata: {lg}"

    allowed_samples = [
        "ITALY: Serie A",
        "ENGLAND: Premier League",
        "SPAIN: LaLiga",
        "FRANCE: Ligue 1",
        "GERMANY: Bundesliga",
        "PORTUGAL: Liga Portugal",
        "SCOTLAND: Premiership",
        "NETHERLANDS: Eredivisie",
    ]
    for lg in allowed_samples:
        assert is_perimeter_league(lg) is True, f"Campionato principale escluso: {lg}"

    now_ts = int(time.time())
    # 10 gare extra + 1 Tier-1 tra 2 giorni: la Tier-1 non deve mai essere tagliata da limit=5
    extras = [
        {"match_id": f"e{i}", "league": "ENGLAND: Championship", "home": f"A{i}", "away": f"B{i}", "status_code": "1", "kickoff_ts": now_ts + 1000 + i * 60}
        for i in range(10)
    ]
    day2 = [
        {"match_id": "d2", "league": "SPAIN: LaLiga", "home": "Sevilla", "away": "Betis", "status_code": "1", "kickoff_ts": now_ts + 2 * 86400}
    ]
    q, tot = _extract_upcoming_queue(extras, [], feed_rows_day2=day2, now_ts=now_ts, limit=5)
    assert tot == 11
    t1 = [x for x in q if x["in_perimeter"]]
    assert len(t1) == 1 and t1[0]["fixture_id"] == "d2" and t1[0]["day_bucket"] == "DOPODOMANI"




