#!/usr/bin/env python3
"""
scripts/setup_telegram_vps.py — Configurazione guidata Telegram per BAgent Live Radar (VPS).

Verifica il TELEGRAM_TOKEN con Telegram (`getMe`), rileva automaticamente il TELEGRAM_CHAT_ID
dal messaggio `/start`, aggiorna `.env` in modo sicuro (chmod 600), invia un messaggio di test
e riavvia `bagent-radar.service`. Non stampa mai il token in chiaro.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"


def _set_env_var(text: str, key: str, value: str) -> str:
    pat = rf"(?m)^{re.escape(key)}=[^\n]*"
    if re.search(pat, text):
        return re.sub(pat, f"{key}={value}", text)
    if text and not text.endswith("\n"):
        text += "\n"
    return text + f"{key}={value}\n"


def _find_chat_id(token: str) -> str:
    resp = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=10).json()
    if not resp.get("ok"):
        return ""
    for upd in reversed(resp.get("result") or []):
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = msg.get("chat") or {}
        if chat.get("id"):
            return str(chat["id"])
    return ""


def main() -> int:
    print("=" * 72)
    print("📲 BAgent Live Radar — Configurazione Rapida Bot Telegram")
    print("=" * 72)

    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=True)
    existing_tok = (os.getenv("TELEGRAM_TOKEN") or "").strip()

    if existing_tok:
        print(f"ℹ️  Nel file .env è già presente un TELEGRAM_TOKEN (lunghezza {len(existing_tok)} caratteri).")
        raw = input("Incolla un NUOVO token da @BotFather (oppure premi Invio per testare quello attuale): ").strip()
        tok = raw.strip("\"' ") if raw else existing_tok
    else:
        tok = input("Incolla il TELEGRAM_TOKEN da @BotFather e premi Invio: ").strip().strip("\"' ")

    if ":" not in tok:
        print("❌ Token non valido: deve contenere i due punti ':' (es. 123456789:AA...).")
        return 1

    try:
        me = requests.get(f"https://api.telegram.org/bot{tok}/getMe", timeout=10).json()
    except Exception as exc:
        print(f"❌ Errore di rete verso Telegram: {exc}")
        return 1

    if not me.get("ok"):
        print(f"❌ Telegram ha rifiutato il token: {me.get('description', 'errore sconosciuto')}")
        return 1

    bot_user = me["result"]["username"]
    print(f"✅ Bot verificato: @{bot_user}")

    cid = _find_chat_id(tok)
    while not cid:
        print(f"\n⚠️  Non vedo ancora nessun messaggio su @{bot_user}.")
        print(f"   1) Apri Telegram e cerca @{bot_user}")
        print("   2) Premi AVVIA (/start) e scrivigli un 'ciao'")
        manual = input("   3) Premi Invio qui per rilevarlo in automatico (oppure scrivi il CHAT_ID a mano): ").strip()
        if manual.lstrip("-").isdigit():
            cid = manual
        else:
            cid = _find_chat_id(tok)

    text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    text = _set_env_var(text, "TELEGRAM_TOKEN", tok)
    text = _set_env_var(text, "TELEGRAM_CHAT_ID", cid)
    ENV_PATH.write_text(text, encoding="utf-8")
    try:
        ENV_PATH.chmod(0o600)
    except Exception:
        pass

    send = requests.post(
        f"https://api.telegram.org/bot{tok}/sendMessage",
        json={
            "chat_id": cid,
            "text": "✅ BAgent Live Radar v2 (VPS Milano) collegato!\nScrivi /status per verificare stato live e quote Netwin.",
        },
        timeout=10,
    ).json()

    if not send.get("ok"):
        print(f"❌ Invio messaggio di test fallito: {send.get('description')}")
        return 1

    print(f"✅ Salvato in {ENV_PATH} (CHAT_ID={cid}) e messaggio di test inviato su Telegram!")

    print("🔄 Riavvio bagent-radar.service...")
    rc = subprocess.run(["systemctl", "restart", "bagent-radar"], check=False).returncode
    if rc == 0:
        print("✅ bagent-radar riavviato! Scrivi /status al bot su Telegram per provarlo.")
    else:
        print("⚠️  Esegui manualmente: systemctl restart bagent-radar")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
