#!/usr/bin/env python3
"""
scripts/probe_netwin_live.py — Auto-discovery leggero (senza browser) degli endpoint
live reali di Netwin (XSport / Microgame) da eseguire direttamente sul VPS italiano.

Scarica l'HTML e i bundle JS di https://www.netwin.it/xsportapp/xsport_desktop/,
estrae i percorsi API Datastore/Live reali, li testa sull'IP italiano e salva
eventuali endpoint live funzionanti in data/netwin_live_endpoints.json per il Radar.
"""

from __future__ import annotations

import json
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import List, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.live.netwin_live_odds import (
    NetwinLiveOddsProvider,
    XSPORT_APP_URL,
    XSPORT_REFERER,
    parse_xsport_live_payload,
)

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Referer": XSPORT_REFERER,
    "Accept": "*/*",
}


def _fetch(url: str, timeout: int = 8) -> Tuple[int, str]:
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, context=_SSL_CTX, timeout=timeout) as r:
            return int(getattr(r, "status", 200)), r.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as he:
        return int(he.code), ""
    except Exception:
        return 0, ""


def discover_from_xsport_js() -> Tuple[Set[str], Set[str], Set[str]]:
    """Ispeziona HTML + JS di xsport_desktop per estrarre Datastore base, metodi get* e systemCode."""
    bases: Set[str] = set()
    methods: Set[str] = set()
    syscodes: Set[str] = set()

    code, html = _fetch(XSPORT_APP_URL)
    print(f"🌐 xsport_desktop HTML -> HTTP {code} ({len(html)} bytes)")
    if code != 200 or not html:
        return bases, methods, syscodes

    scripts = re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', html, flags=re.IGNORECASE)
    corpus = [html]
    for src in scripts[:15]:
        full = urllib.parse.urljoin(XSPORT_APP_URL, src)
        if "netwin.it" not in full and not src.startswith("/") and not src.startswith("."):
            continue
        sc, body = _fetch(full, timeout=10)
        if sc == 200 and body:
            corpus.append(body)

    full_text = "\n".join(corpus)
    for m in re.findall(r"(?:https?://[^\s\"'`]+)?/[A-Za-z0-9_-]*Datastore(?:/[A-Za-z0-9_]+)?", full_text):
        bases.add(m.strip())
    for m in re.findall(r"\b(get[A-Z][A-Za-z0-9_]{3,40})\b", full_text):
        if any(k in m.lower() for k in ("live", "albero", "palinsest", "event", "torneo", "sport", "quote", "match")):
            methods.add(m)
    for m in re.findall(r'systemCode["\']?\s*[:=]\s*["\']([A-Z0-9_]{3,20})["\']', full_text):
        syscodes.add(m)
    for m in re.findall(r"wss?://[^\s\"'`<>]+", full_text):
        if any(k in m.lower() for k in ("live", "sport", "netwin", "microgame", "eplay")):
            bases.add(m)

    return bases, methods, syscodes


def main() -> int:
    print("=" * 78)
    print("🔎 NETWIN LIVE ENDPOINT PROBE (VPS Italiano)")
    print("=" * 78)

    bases, methods, syscodes = discover_from_xsport_js()
    print(f"📦 Datastore/WS trovati nei JS : {sorted(bases)[:20]}")
    print(f"🧩 Metodi get* rilevanti       : {sorted(methods)[:25]}")
    print(f"🔑 systemCode rilevati         : {sorted(syscodes) or ['(fallback EPLAY24)']}")

    provider = NetwinLiveOddsProvider()
    sc_list: List[str] = list(dict.fromkeys(list(syscodes) + ["EPLAY24", "WINBET", "NETWIN"]))

    # Costruisci lista di URL live candidati dai metodi scoperti + noti
    live_methods = sorted(
        {m for m in methods if "live" in m.lower()}
        | {
            "getEventiLive",
            "getEventiLiveBySport",
            "getLiveOverview",
            "getPalinsestoLive",
            "getAlberoLive",
            "getSportLive",
            "getLiveEvents",
            "getEventiInCorso",
        }
    )

    candidate_bases = sorted(
        {
            urllib.parse.urljoin("https://www.netwin.it/", b.split("/get")[0]).rstrip("/")
            for b in bases
            if "datastore" in b.lower() and not b.startswith("ws")
        }
        | {
            "https://www.netwin.it/XSportDatastore",
            "https://www.netwin.it/XLiveDatastore",
        }
    )

    print("\n🧪 Test endpoint live candidati:")
    found_urls: List[str] = []
    for base in candidate_bases:
        for sc in sc_list[:2]:
            for meth in live_methods:
                url = f"{base}/{meth}?systemCode={sc}&lingua=IT&hash=&sportId=1"
                code, raw = _fetch(url, timeout=6)
                if code == 200 and len(raw) > 50:
                    parsed = {}
                    try:
                        parsed = parse_xsport_live_payload(json.loads(raw))
                    except Exception:
                        pass
                    print(f"  ✅ HTTP 200 | {len(raw):>7} B | {len(parsed):>2} gare parsate | {url}")
                    if parsed or len(raw) > 200:
                        found_urls.append(url)
                        if parsed:
                            provider.save_working_url(url)
                elif code not in (0, 404):
                    print(f"  ⚠️ HTTP {code} | {len(raw):>7} B | {url}")

    # Test anche getAlberoSport (albero tornei pre-match) per verificare accesso al palinsesto
    print("\n📋 Test palinsesto pre-match (albero sport):")
    for meth in ("getAlberoSport", "getSport", "getManifestazioni", "getPalinsesto"):
        for sc in sc_list[:2]:
            url = f"https://www.netwin.it/XSportDatastore/{meth}?systemCode={sc}&lingua=IT&hash="
            code, raw = _fetch(url, timeout=6)
            if code == 200 and len(raw) > 50:
                print(f"  ✅ HTTP 200 | {len(raw):>7} B | {url}")
                print(f"     preview: {raw[:180].replace(chr(10), ' ')}")

    print("\n" + "=" * 78)
    if found_urls:
        print(f"🎯 Salvati endpoint live in: {provider.endpoints_cache_path}")
    else:
        print("ℹ️  Nessun endpoint live JSON con gare attive trovato in questo istante.")
        print("   Incolla l'output qui in chat così agganciamo il formato esatto di Netwin!")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
