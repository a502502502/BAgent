import json
import os
import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

root = r"C:\Users\demarj\.gemini\antigravity\scratch\BAgent"
db_paths = [
    os.path.join(root, "data", "bagent.db"),
    os.path.join(root, "storage", "database", "bagent.db"),
]
active_tickets_file = os.path.join(root, "data", "active_user_tickets.json")

tickets_won = [
    {
        "ticket_id": "TICKET_03DIC_UZBEKISTAN_QUARTINA_700141",
        "date_created": "2026-12-03T11:11:00+01:00",
        "description": "Quartina Protetta Uzbekistan Superliga 30a giornata (Codice Netwin 700141)",
        "booking_code": "700141",
        "num_legs": 4,
        "total_odds": 4.10,
        "stake_eur": 20.00,
        "payout_eur": 82.00,
        "profit_loss_eur": 62.00,
        "status": "WON",
        "strategy_type": "UZBEKISTAN_QUARTINA_PROTETTA",
        "notes": "Netwin Booking Code: 700141 | Stake 20 EUR -> Payout 82.00 EUR (+62.00 EUR)",
        "legs": [
            ("TICKET_03DIC_UZBEKISTAN_QUARTINA_700141", "Navbahor - Kokand 1912", "Uzbekistan Superliga", "COMBO", "1 + Over 1.5", 1.41, 0.74, 4.3, "WON", 0.0),
            ("TICKET_03DIC_UZBEKISTAN_QUARTINA_700141", "Lokomotiv Tashkent - Buxoro", "Uzbekistan Superliga", "COMBO", "1X + Over 1.5", 1.33, 0.78, 3.7, "WON", 0.0),
            ("TICKET_03DIC_UZBEKISTAN_QUARTINA_700141", "Xorazm Fk Urganch - Fc Nasaf", "Uzbekistan Superliga", "COMBO", "X2 + Under 3.5", 1.62, 0.68, 10.2, "WON", 0.0),
            ("TICKET_03DIC_UZBEKISTAN_QUARTINA_700141", "Dinamo Samarcanda - Fk Termez Surkhon", "Uzbekistan Superliga", "COMBO", "1X + Under 4.5", 1.35, 0.78, 5.3, "WON", 0.0),
        ],
    },
    {
        "ticket_id": "TICKET_03DIC_UZBEKISTAN_INTEGRALE_513825",
        "date_created": "2026-12-03T11:11:00+01:00",
        "description": "Integrale 5 Match Uzbekistan Superliga 30a giornata (Codice Netwin 513825)",
        "booking_code": "513825",
        "num_legs": 5,
        "total_odds": 9.32,
        "stake_eur": 10.00,
        "payout_eur": 93.20,
        "profit_loss_eur": 83.20,
        "status": "WON",
        "strategy_type": "UZBEKISTAN_INTEGRALE_QUOTA_ALTA",
        "notes": "Netwin Booking Code: 513825 | Stake 10 EUR -> Payout base 93.20 EUR (+83.20 EUR, escluso eventuale bonus multipla)",
        "legs": [
            ("TICKET_03DIC_UZBEKISTAN_INTEGRALE_513825", "Navbahor - Kokand 1912", "Uzbekistan Superliga", "COMBO", "1 + Over 1.5", 1.41, 0.74, 4.3, "WON", 0.0),
            ("TICKET_03DIC_UZBEKISTAN_INTEGRALE_513825", "Lokomotiv Tashkent - Buxoro", "Uzbekistan Superliga", "1X2", "1", 1.48, 0.71, 5.1, "WON", 0.0),
            ("TICKET_03DIC_UZBEKISTAN_INTEGRALE_513825", "Xorazm Fk Urganch - Fc Nasaf", "Uzbekistan Superliga", "COMBO", "X2 + Under 3.5", 1.62, 0.68, 10.2, "WON", 0.0),
            ("TICKET_03DIC_UZBEKISTAN_INTEGRALE_513825", "Dinamo Samarcanda - Fk Termez Surkhon", "Uzbekistan Superliga", "COMBO", "1X + Under 3.5", 1.67, 0.65, 8.6, "WON", 0.0),
            ("TICKET_03DIC_UZBEKISTAN_INTEGRALE_513825", "Fc Bunyodkor - Qizilqum", "Uzbekistan Superliga", "GG/NG", "Gol", 1.65, 0.64, 5.6, "WON", 0.0),
        ],
    },
]

# 1. Update both SQLite DBs
for dbp in db_paths:
    if not os.path.exists(dbp):
        continue
    conn = sqlite3.connect(dbp)
    cur = conn.cursor()
    for t in tickets_won:
        cur.execute(
            """
            INSERT OR REPLACE INTO ticket_ledger
            (ticket_id, date_created, description, num_legs, total_odds, stake_eur, payout_eur, profit_loss_eur, status, strategy_type, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                t["ticket_id"], t["date_created"], t["description"], t["num_legs"],
                t["total_odds"], t["stake_eur"], t["payout_eur"], t["profit_loss_eur"],
                t["status"], t["strategy_type"], t["notes"],
            ),
        )
        cur.execute("DELETE FROM bet_leg_ledger WHERE ticket_id = ?", (t["ticket_id"],))
        for leg in t["legs"]:
            cur.execute(
                """
                INSERT INTO bet_leg_ledger
                (ticket_id, match_name, tournament, market_category, selection, odds, estimated_prob, edge_pct, result_status, clv_pct)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                leg,
            )

    # Check bankroll_history schema and log current profit if table exists
    cols = [c[1] for c in cur.execute("PRAGMA table_info(bankroll_history)").fetchall()]
    last_bh = cur.execute("SELECT * FROM bankroll_history ORDER BY rowid DESC LIMIT 1").fetchone()
    print(f"DB {os.path.relpath(dbp, root)} updated! bankroll_history cols={cols}, last={last_bh}")
    conn.commit()
    conn.close()

# 2. Update active_user_tickets.json
active_tickets = []
if os.path.exists(active_tickets_file):
    with open(active_tickets_file, "r", encoding="utf-8") as f:
        active_tickets = json.load(f)

for t in tickets_won:
    entry = {
        "ticket_id": t["ticket_id"],
        "date_created": t["date_created"],
        "stake_eur": t["stake_eur"],
        "total_odds": t["total_odds"],
        "potential_payout_eur": t["payout_eur"],
        "actual_payout_eur": t["payout_eur"],
        "profit_loss_eur": t["profit_loss_eur"],
        "status": "WON",
        "booking_code": t["booking_code"],
        "strategy": t["strategy_type"],
        "legs": [
            {
                "match": leg[1],
                "tournament": leg[2],
                "market": leg[4],
                "odds": leg[5],
                "status": "WON",
            }
            for leg in t["legs"]
        ],
    }
    if any(x.get("ticket_id") == t["ticket_id"] for x in active_tickets):
        active_tickets = [entry if x.get("ticket_id") == t["ticket_id"] else x for x in active_tickets]
    else:
        active_tickets.append(entry)

with open(active_tickets_file, "w", encoding="utf-8") as f:
    json.dump(active_tickets, f, indent=2, ensure_ascii=False)

print("active_user_tickets.json updated successfully!")
