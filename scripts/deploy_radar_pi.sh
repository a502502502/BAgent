#!/bin/bash
# ==============================================================================
# scripts/deploy_radar_pi.sh
# Installa e avvia il BAgent Live Radar 24/7 su Raspberry Pi (systemd)
# con Flashscore Delta 15', Comandi Telegram, Diario Hit Rate, Hedge e Dashboard Web.
#
# Uso su Raspberry Pi (pi@bagent.local / pi@100.120.216.25):
#   chmod +x scripts/deploy_radar_pi.sh && ./scripts/deploy_radar_pi.sh
# ==============================================================================

set -euo pipefail

CURRENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(whoami)"
SERVICE_FILE="/etc/systemd/system/bagent-radar.service"
PORT="${RADAR_PORT:-8765}"
BANKROLL="${BANKROLL_EUR:-200}"
INTERVAL="${RADAR_INTERVAL:-45}"

echo "🚀 [1/4] Aggiornamento BAgent da GitHub..."
cd "$CURRENT_DIR"
git pull origin main

echo "📦 [2/4] Verifica virtualenv e dipendenze..."
if [ ! -d "$CURRENT_DIR/venv" ]; then
  python3 -m venv "$CURRENT_DIR/venv"
fi
source "$CURRENT_DIR/venv/bin/activate"
pip install -q --upgrade pip
pip install -q -r requirements.txt

echo "⚙️ [3/4] Creazione servizio systemd (bagent-radar.service)..."
sudo bash -c "cat <<EOF > $SERVICE_FILE
[Unit]
Description=BAgent Live Radar v2 (Flashscore + Delta 15m + Telegram + Web Dashboard)
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$CURRENT_DIR
ExecStart=$CURRENT_DIR/venv/bin/python $CURRENT_DIR/scripts/live_monitor.py --bankroll $BANKROLL --interval $INTERVAL --dashboard --port $PORT
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF"

echo "🔄 [4/4] Abilitazione e avvio servizio bagent-radar..."
sudo systemctl daemon-reload
sudo systemctl enable bagent-radar.service
sudo systemctl restart bagent-radar.service

echo ""
echo "=============================================================================="
echo "✅ BAgent Live Radar v2 attivo 24/7 su Raspberry Pi!"
echo "   • Stato servizio : sudo systemctl status bagent-radar"
echo "   • Log live       : sudo journalctl -u bagent-radar -f"
echo "   • Dashboard LAN  : http://bagent.local:$PORT"
echo "   • Tailscale      : http://100.120.216.25:$PORT"
echo "   • Comandi TG     : /status  /live  /stats  /mute  /all  /perimeter"
echo "=============================================================================="
