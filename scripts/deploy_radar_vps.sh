#!/bin/bash
# ==============================================================================
# scripts/deploy_radar_vps.sh
# Installa, mette in sicurezza e avvia BAgent Live Radar v2 (24/7) su VPS Ubuntu
# (es. Server.IT Milano, OVHcloud, Seeweb).
#
# Include:
#   - Dipendenze di sistema + virtualenv leggero (veloce anche su 2 GB RAM)
#   - Wizard sicuro per .env (Telegram + password Dashboard Web, chmod 600)
#   - Firewall UFW (SSH 22 + Dashboard 8765)
#   - Servizio systemd bagent-radar.service con riavvio automatico
#   - Test di raggiungibilità Flashscore e Netwin dall'IP del VPS
#
# Uso sul VPS (dopo git clone):
#   chmod +x scripts/deploy_radar_vps.sh && ./scripts/deploy_radar_vps.sh
# ==============================================================================

set -euo pipefail

CURRENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-$(whoami)}"
SERVICE_FILE="/etc/systemd/system/bagent-radar.service"
PORT="${RADAR_PORT:-8765}"
INTERVAL="${RADAR_INTERVAL:-45}"
SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  SUDO="sudo"
fi

echo "=============================================================================="
echo "📡 BAgent Live Radar v2 — Setup VPS Ubuntu 24/7"
echo "=============================================================================="

echo "📦 [1/6] Installazione pacchetti base di sistema..."
$SUDO apt-get update -qq
$SUDO apt-get install -y -qq git python3 python3-venv python3-pip curl ufw tzdata >/dev/null
$SUDO timedatectl set-timezone Europe/Rome 2>/dev/null || true

echo "🐍 [2/6] Creazione virtualenv Python e dipendenze Radar..."
cd "$CURRENT_DIR"
if [ ! -d "$CURRENT_DIR/venv" ]; then
  python3 -m venv "$CURRENT_DIR/venv"
fi
"$CURRENT_DIR/venv/bin/pip" install -q --upgrade pip
"$CURRENT_DIR/venv/bin/pip" install -q \
  requests>=2.31.0 \
  python-dotenv>=1.0.0 \
  numpy>=1.26.0 \
  scipy>=1.13.0 \
  rich>=13.7.0 \
  httpx>=0.27.0 \
  beautifulsoup4>=4.12.0

echo "🔐 [3/6] Configurazione .env (Telegram + Password Dashboard)..."
ENV_FILE="$CURRENT_DIR/.env"
if [ ! -f "$ENV_FILE" ]; then
  echo ""
  echo "Inserisci i parametri locali (restano SOLO nel file .env del VPS con permessi 600):"
  read -r -p "  • TELEGRAM_TOKEN (lascia vuoto per saltare): " TG_TOKEN
  read -r -p "  • TELEGRAM_CHAT_ID (lascia vuoto per saltare): " TG_CHAT_ID
  read -r -p "  • Bankroll iniziale EUR [200]: " INPUT_BANKROLL
  INPUT_BANKROLL="${INPUT_BANKROLL:-200}"
  read -r -p "  • Utente Dashboard Web [bagent]: " DASH_USER
  DASH_USER="${DASH_USER:-bagent}"
  read -r -s -p "  • Password Dashboard Web (consigliata su VPS pubblico): " DASH_PASS
  echo ""

  cat <<EOF > "$ENV_FILE"
TELEGRAM_TOKEN=${TG_TOKEN}
TELEGRAM_CHAT_ID=${TG_CHAT_ID}
BANKROLL_EUR=${INPUT_BANKROLL}
RADAR_PORT=${PORT}
RADAR_INTERVAL=${INTERVAL}
RADAR_DASHBOARD_USER=${DASH_USER}
RADAR_DASHBOARD_PASS=${DASH_PASS}
EOF
  chmod 600 "$ENV_FILE"
  echo "  ✅ File .env creato e protetto (chmod 600)."
else
  echo "  ℹ️  File .env già presente — mantengo la configurazione esistente."
fi

# Leggi eventuali override da .env in modo sicuro
BANKROLL_VAL="$(grep -E '^BANKROLL_EUR=' "$ENV_FILE" | tail -n1 | cut -d'=' -f2- || true)"
BANKROLL_VAL="${BANKROLL_VAL:-200}"
PORT_VAL="$(grep -E '^RADAR_PORT=' "$ENV_FILE" | tail -n1 | cut -d'=' -f2- || true)"
PORT_VAL="${PORT_VAL:-$PORT}"
INTERVAL_VAL="$(grep -E '^RADAR_INTERVAL=' "$ENV_FILE" | tail -n1 | cut -d'=' -f2- || true)"
INTERVAL_VAL="${INTERVAL_VAL:-$INTERVAL}"

echo "🛡️  [4/6] Configurazione firewall UFW (SSH 22 + Dashboard $PORT_VAL)..."
$SUDO ufw allow 22/tcp >/dev/null 2>&1 || true
$SUDO ufw allow "${PORT_VAL}/tcp" >/dev/null 2>&1 || true
$SUDO ufw --force enable >/dev/null 2>&1 || true

echo "⚙️  [5/6] Creazione e avvio servizio systemd (bagent-radar.service)..."
$SUDO bash -c "cat <<EOF > $SERVICE_FILE
[Unit]
Description=BAgent Live Radar v2 (Flashscore + Delta 15m + Telegram + Web Dashboard)
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
WorkingDirectory=$CURRENT_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$CURRENT_DIR/venv/bin/python $CURRENT_DIR/scripts/live_monitor.py --bankroll $BANKROLL_VAL --interval $INTERVAL_VAL --dashboard --port $PORT_VAL
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF"

$SUDO systemctl daemon-reload
$SUDO systemctl enable bagent-radar.service >/dev/null
$SUDO systemctl restart bagent-radar.service
sleep 3

echo "🌐 [6/6] Verifica servizio locale e connettività feed (Flashscore + Netwin)..."
PUBLIC_IP="$(curl -s --max-time 5 https://api.ipify.org || echo 'IP_DEL_VPS')"

if ! $SUDO systemctl is-active --quiet bagent-radar.service; then
  echo ""
  echo "❌ ERRORE: bagent-radar.service non è attivo! Ultimi log:"
  $SUDO journalctl -u bagent-radar -n 30 --no-pager || true
  exit 1
fi

LOCAL_DASH_CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:${PORT_VAL}/" || echo '000')"
FS_CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 -H 'x-fsign: SW9D1eZo' 'https://global.flashscore.ninja/2/x/feed/f_1_0_2_it_1' || echo '000')"
NW_SUMMARY="$("$CURRENT_DIR/venv/bin/python" -c "from services.live.netwin_live_odds import NetwinLiveOddsProvider; p = NetwinLiveOddsProvider(); m = p.fetch_live_odds(force=True); print(f'{p.last_status} ({len(m)} match)')" 2>/dev/null || echo 'non disponibile')"

echo ""
echo "=============================================================================="
echo "✅ BAgent Live Radar v2 ATTIVO 24/7 sul VPS!"
echo "------------------------------------------------------------------------------"
echo "   • IP Pubblico VPS : $PUBLIC_IP"
echo "   • Dashboard Web   : http://${PUBLIC_IP}:${PORT_VAL}  (check locale HTTP $LOCAL_DASH_CODE)"
echo "   • Flashscore feed : HTTP $FS_CODE $([ "$FS_CODE" = "200" ] && echo '(OK ✅)' || echo '(verifica log)')"
echo "   • Netwin live API : $NW_SUMMARY"
echo "------------------------------------------------------------------------------"
echo "   • Stato servizio  : systemctl status bagent-radar --no-pager"
echo "   • Log in diretta  : journalctl -u bagent-radar -f"
echo "   • Riavvio rapido  : systemctl restart bagent-radar"
echo "   • Comandi TG      : /status  /live  /stats  /mute  /all  /perimeter"
echo "=============================================================================="
