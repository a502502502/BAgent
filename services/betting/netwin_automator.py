"""
services/betting/netwin_automator.py — Motore Playwright v2.0 per l'automazione affidabile di Netwin.it.
Esegue la ricerca delle partite, selezione delle quote tramite selettori verificati (.contenitoreSingolaQuota),
compilazione della schedina multipla e generazione istantanea del CODICE DI PRENOTAZIONE A 6 CIFRE.
"""

from __future__ import annotations
import os
import time
import json
import re
import logging
from pathlib import Path
from typing import Optional, Any, Dict, List

from playwright.sync_api import sync_playwright, Page, BrowserContext

from config.settings import NETWIN_SESSION_DIR
from services.betting.netwin_market_parser import (
    NetwinMarketAction,
    UnsupportedNetwinMarket,
    market_tab_labels,
    outcome_search_texts,
    parse_netwin_selection,
)

logger = logging.getLogger("NetwinAutomator")

_SECONDARY_FAMILIES = frozenset({"COMBO", "MULTIGOL", "CORNER", "NEXT_GOAL", "CHANCE_MIX"})


def _parsed_action(market: str, pick: str) -> Optional[NetwinMarketAction]:
    try:
        return parse_netwin_selection(market, pick)
    except UnsupportedNetwinMarket:
        return None


def _needs_secondary_panel(action: NetwinMarketAction) -> bool:
    return action.family in _SECONDARY_FAMILIES

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
RECEIPTS_DIR = ROOT_DIR / "reports" / "receipts"
NETWIN_URL = "https://www.netwin.it/scommesse"


def _ou_line(pick: str) -> float | None:
    found = re.search(r"(\d+(?:[.,]\d+)?)", pick)
    if found is None:
        return None
    return float(found.group(1).replace(",", "."))


def _use_installed_chromium() -> None:
    """Il percorso browser della sandbox è vuoto: usa il Chromium già scaricato in locale."""
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or ""
    bundled = Path(configured) / "chromium-1234" / "chrome-win64" / "chrome.exe" if configured else None
    if bundled is not None and bundled.exists():
        return
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright" / "chromium-1234" / "chrome-win64" / "chrome.exe"
    if local.exists():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(local.parent.parent.parent)

class NetwinAutomator:
    """
    Automatore Playwright per Netwin.it (XSport Engine).
    Genera codici di prenotazione a 6 cifre per caricare istantaneamente multiple e sistemi su Netwin.
    """

    def __init__(self, headless: bool = True):
        self.headless = headless
        RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)
        self._playwright = None
        self._context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None

    def start(self) -> Page:
        """Inizializza il browser Chromium con configurazione stealth."""
        if self.page and not self.page.is_closed():
            return self.page

        logger.info(f"Avvio Browser Chromium Netwin (Headless: {self.headless})...")
        _use_installed_chromium()
        self._playwright = sync_playwright().start()

        user_agent = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        )

        session_dir = NETWIN_SESSION_DIR
        session_dir.mkdir(parents=True, exist_ok=True)
        self._context = self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(session_dir),
            headless=self.headless,
            viewport={"width": 1440, "height": 900},
            user_agent=user_agent,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage"
            ]
        )

        self.page = self._context.pages[0] if self._context.pages else self._context.new_page()
        self.page.set_default_timeout(20000)
        return self.page

    def close(self):
        """Chiude il browser e pulisce le risorse."""
        try:
            if self._context:
                self._context.close()
            if self._playwright:
                self._playwright.stop()
        except Exception as e:
            logger.warning(f"Errore chiusura browser: {e}")
        finally:
            self._context = None
            self._playwright = None
            self.page = None
            logger.info("Browser Netwin chiuso.")

    def open_sportsbook(self) -> bool:
        """Carica la pagina principale di Netwin Scommesse e chiude il banner Cookiebot."""
        self.start()
        try:
            logger.info(f"Caricamento {NETWIN_URL}...")
            self.page.set_viewport_size({"width": 1440, "height": 900})
            self.page.goto(NETWIN_URL, timeout=35000)
            self.page.wait_for_timeout(2500)

            # Chiusura Cookiebot
            self._accept_cookies_if_present()
            return True
        except Exception as e:
            logger.error(f"Errore caricamento Netwin: {e}")
            return False

    def _accept_cookies_if_present(self):
        """Chiude il banner Cookiebot e rimuove eventuali popup promozionali bloccanti."""
        try:
            accept_btn = self.page.locator("button:has-text('Accetta tutti'), #CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll").first
            if accept_btn.is_visible(timeout=2500):
                accept_btn.click()
                logger.info("[OK] Banner Cookiebot chiuso.")
                self.page.wait_for_timeout(500)
        except Exception:
            pass

        # Rimuove modal promozionali sovrapposti (es. #cg-comunicazioni-landing-modal)
        try:
            self.page.evaluate("""() => {
                const modals = document.querySelectorAll('#cg-comunicazioni-landing-modal, .cg-promo-message-modal-defaultsize, .modal.show, .modal-backdrop');
                modals.forEach(m => {
                    m.remove();
                });
                document.body.classList.remove('modal-open');
            }""")
            logger.info("[OK] Popup promozionali e modal ripuliti con successo.")
        except Exception:
            pass

    def clear_betslip(self) -> bool:
        """Svuota il carrello scommesse da selezioni residue."""
        try:
            removed = 0
            for _ in range(12):
                trash = self.page.locator(".grid-schedina_bottone-generico").first
                if not trash.is_visible(timeout=800):
                    break
                trash.click()
                removed += 1
                self.page.wait_for_timeout(300)
            if removed:
                logger.info(f"Carrello scommesse svuotato ({removed}).")
        except Exception:
            pass
        return True

    def search_match(self, team_name: str) -> bool:
        """Cerca un match nella barra di ricerca #match-search-input."""
        try:
            self._accept_cookies_if_present()
            search_input = self.page.locator("#match-search-input").first
            search_input.wait_for(state="visible", timeout=10000)
            search_input.click()
            search_input.fill("")
            search_input.fill(team_name)
            self.page.keyboard.press("Enter")
            self.page.wait_for_timeout(2500)
            logger.info(f"Ricerca per '{team_name}' inviata.")
            return True
        except Exception as e:
            logger.error(f"Errore ricerca '{team_name}': {e}")
            return False

    def click_match_row(self, team_name: str, opponent: str = "") -> bool:
        """Clicca la riga del match. Se c'è l'avversario, preferisce quella riga (evita omonimi)."""
        try:
            clean_name = re.sub(r"[^a-zA-Z0-9 ]", "", team_name).strip()
            first_word = clean_name.split()[0] if clean_name.split() else clean_name
            wanted = {clean_name.casefold(), first_word.casefold()}
            opp_words = [
                w for w in re.sub(r"[^a-zA-Z0-9 ]", "", opponent or "").split() if len(w) >= 3
            ]

            rows = self.page.locator(".contenitoreRiga")
            if first_word:
                rows = rows.filter(has_text=re.compile(first_word, re.I))
            if opp_words:
                for word in sorted(opp_words, key=len, reverse=True):
                    narrowed = rows.filter(has_text=re.compile(word, re.I))
                    if narrowed.count():
                        rows = narrowed
                        break

            if rows.count():
                # Scegli la prima riga visibile escludendo le righe promo multi-partita ("A / B 30/11 / C / D")
                row = None
                for i in range(rows.count()):
                    candidate = rows.nth(i)
                    try:
                        if not candidate.is_visible():
                            continue
                        row_txt = " ".join(candidate.inner_text().split())
                        if row_txt.count(" / ") >= 2:
                            continue
                        row = candidate
                        break
                    except Exception:
                        continue
                if row is None:
                    row = rows.first
                try:
                    row.scroll_into_view_if_needed(timeout=3000)
                except Exception:
                    pass
                # Preferisci il <p> con il nome casa dentro la riga giusta
                names = row.locator("p")
                for index in range(names.count()):
                    name = names.nth(index)
                    try:
                        if not name.is_visible():
                            continue
                        text = " ".join(name.inner_text().split()).casefold()
                    except Exception:
                        continue
                    if text.count(" / ") >= 2:
                        continue
                    if text not in wanted and first_word.casefold() not in text:
                        continue
                    name.click()
                    logger.info(f"Riga match '{text}' cliccata (opp={opponent!r}).")
                    self.page.wait_for_timeout(1500)
                    return True
                # Fallback: click sulla riga intera
                row.click(force=True)
                logger.info(f"Riga match click fallback per '{team_name}' (opp={opponent!r}).")
                self.page.wait_for_timeout(1500)
                return True

            # Ultimo fallback: comportamento storico su tutti i <p>
            for scope in (".contenitoreRiga p", "p"):
                names = self.page.locator(scope)
                for index in range(names.count()):
                    name = names.nth(index)
                    try:
                        if not name.is_visible():
                            continue
                        text = " ".join(name.inner_text().split()).casefold()
                    except Exception:
                        continue
                    if text not in wanted:
                        continue
                    name.click()
                    logger.info(f"Riga match '{text}' cliccata per aprire i mercati.")
                    self.page.wait_for_timeout(1500)
                    return True
        except Exception as e:
            logger.warning(f"Impossibile cliccare riga match '{team_name}': {e}")
        return False

    def select_outcome(self, market: str, pick: str, target_odd: Optional[float] = None) -> bool:
        """
        Seleziona la quota desiderata nella tabella della partita.
        Supporta 1X2, Doppia Chance (1X, X2, 12), Under/Over (2.5, 1.5, 3.5), Gol/NoGol.
        Combo, MultiGol e corner aprono prima il pannello secondario: non stanno nella striscia a 10 colonne.
        """
        try:
            pick_clean = str(pick).strip().upper()
            market_clean = str(market).strip().upper()
            action = _parsed_action(market, pick)

            if (
                action is not None
                and action.family == "COMBO"
                and action.combo_type == "MULTIGOL"
                and action.combo_result in {"1X", "X2", "12"}
            ):
                if self._click_dc_multigol(action):
                    logger.info(f"[OK] Combo {action.combo_result} + MultiGol {action.combo_multigol_range} selezionata.")
                    return True
                logger.warning(f"Combo DC+MG non selezionata per {pick!r}.")

            if action is not None and action.family == "MULTIGOL" and action.multigol_range:
                if self._click_plain_multigol(action):
                    logger.info(f"[OK] MultiGol {action.multigol_range} selezionato.")
                    return True
                logger.warning(f"MultiGol {action.multigol_range} non selezionato per {pick!r}.")

            if (
                action is not None
                and action.family == "COMBO"
                and action.combo_type == "OU"
                and action.combo_result in {"1", "X", "2"}
            ):
                if self._click_result_ou(action):
                    logger.info(f"[OK] Combo {action.combo_result} + {action.combo_ou_side} {action.combo_ou_line:g} selezionata.")
                    return True
                logger.warning(f"Combo 1X2+U/O non selezionata per {pick!r}.")

            if (
                action is not None
                and action.family == "COMBO"
                and action.combo_type == "OU"
                and action.combo_result in {"1X", "X2", "12"}
            ):
                if self._click_dc_ou(action):
                    logger.info(
                        f"[OK] Combo {action.combo_result} + "
                        f"{action.combo_ou_side} {action.combo_ou_line:g} selezionata."
                    )
                    return True
                logger.warning(f"Combo DC+U/O non selezionata per {pick!r}.")

            if action is not None and _needs_secondary_panel(action):
                self._open_market_panel(action)
                if self._click_exact_odd(target_odd, action) or self._click_by_hint(action):
                    logger.info(f"[OK] Quota secondaria {action.family} selezionata per {pick!r}.")
                    return True
                logger.warning(f"Pannello {action.family} aperto, selezione non trovata per {pick!r}.")
                return False

            # 1. Mercato 1X2
            if pick_clean in ["1", "X", "2"] and ("1X2" in market_clean or "ESITO" in market_clean or market_clean == ""):
                col_index = 0 if pick_clean == "1" else (1 if pick_clean == "X" else 2)
                # I contenitori quota 1X2 sono i primi 3 .contenitoreSingolaQuota della riga
                odds = self.page.locator(".contenitoreSingolaQuota").all()
                if len(odds) >= 3:
                    odds[col_index].click()
                    logger.info(f"[OK] Quota 1X2 ({pick_clean}) selezionata con successo.")
                    self.page.wait_for_timeout(800)
                    return True

            # 2. Doppia Chance (1X, 12, X2)
            if pick_clean in ["1X", "12", "X2"] or "DOPPIA CHANCE" in market_clean:
                dc_index = 3 if pick_clean == "1X" else (4 if pick_clean == "12" else 5)
                odds = self.page.locator(".contenitoreSingolaQuota").all()
                if len(odds) >= 6:
                    odds[dc_index].click()
                    logger.info(f"[OK] Doppia Chance ({pick_clean}) selezionata con successo.")
                    self.page.wait_for_timeout(800)
                    return True

            # 3. Under / Over sulla riga della squadra, linea 0.5 … 5.5
            if ("UNDER" in pick_clean or "OVER" in pick_clean) and "+" not in pick_clean:
                if self._click_row_ou(pick_clean):
                    return True

            # 4. Gol / NoGol
            if "GOL" in pick_clean or "GG" in pick_clean or "NG" in pick_clean:
                is_gol = any(k in pick_clean for k in ["GOL", "GG", "SI", "YES"]) and "NO" not in pick_clean
                gng_target = 8 if is_gol else 9
                odds = self.page.locator(".contenitoreSingolaQuota").all()
                if len(odds) >= 10:
                    odds[gng_target].click()
                    logger.info(f"[OK] Quota Gol/NoGol ({pick_clean}) selezionata con successo.")
                    self.page.wait_for_timeout(800)
                    return True

            # 5. Fallback: cerca per valore di quota se fornito
            if self._click_exact_odd(target_odd):
                logger.info(f"[OK] Quota trovata per valore esatto @{float(target_odd):.2f}.")
                return True

        except Exception as e:
            logger.error(f"Errore selezione esito {market} - {pick}: {e}")

        return False

    def _open_market_panel(self, action: NetwinMarketAction) -> bool:
        """Apre il tab Combo, MultiGol o Angoli. Senza pagina non alza eccezioni."""
        if self.page is None:
            return False
        for label in market_tab_labels(action):
            if self._click_tab(re.escape(label)):
                return True
        if action.family == "CORNER":
            pattern = "ANGOLI|CORNER|COMBO"
        elif action.family == "NEXT_GOAL":
            pattern = "PROSSIMO GOL|NEXT GOAL"
        elif action.family == "MULTIGOL" or action.combo_type == "MULTIGOL":
            pattern = "MULTIGOL|COMBO"
        else:
            pattern = "COMBO|MULTIGOL|ANGOLI"
        return self._click_tab(pattern)

    def _click_tab(self, pattern: str) -> bool:
        if self.page is None:
            return False
        try:
            tab = self.page.locator(f":text-matches('{pattern}', 'i')").first
            if tab.is_visible(timeout=1200):
                tab.click()
                self.page.wait_for_timeout(600)
                return True
        except Exception as exc:
            logger.warning(f"Tab Netwin '{pattern}' non aperto: {exc}")
        return False

    def _click_by_hint(self, action: NetwinMarketAction) -> bool:
        """Clicca la quota del mercato anche se il prezzo SNAI non è quello Netwin."""
        if self.page is None:
            return False
        hints = [hint.lower() for hint in outcome_search_texts(action) if len(hint) >= 5]
        hints.sort(key=len, reverse=True)
        buttons = self.page.locator(".contenitoreSingolaQuota")
        try:
            count = buttons.count()
        except Exception:
            return False
        for hint in hints:
            for index in range(count):
                button = buttons.nth(index)
                try:
                    blob = " ".join(button.inner_text().split()).lower()
                    if hint not in blob or not button.is_visible():
                        continue
                    button.click()
                    self.page.wait_for_timeout(800)
                    return True
                except Exception:
                    continue
        return False

    def _click_exact_odd(self, target_odd: Optional[float], action: Optional[NetwinMarketAction] = None) -> bool:
        """Clicca il .contenitoreSingolaQuota della quota verificata, preferendo la riga del mercato."""
        if self.page is None or not target_odd or float(target_odd) <= 1.0:
            return False
        odd_str = f"{float(target_odd):.2f}"
        hints = [hint.lower() for hint in outcome_search_texts(action)] if action is not None else []
        buttons = self.page.locator(".contenitoreSingolaQuota")
        try:
            count = buttons.count()
        except Exception:
            count = 0
        fallback = None
        for index in range(count):
            button = buttons.nth(index)
            try:
                blob = button.inner_text()
            except Exception:
                continue
            if odd_str not in blob:
                continue
            if fallback is None:
                fallback = button
            if hints and any(hint in blob.lower() for hint in hints):
                button.click()
                self.page.wait_for_timeout(800)
                return True
        if fallback is not None:
            try:
                if fallback.is_visible(timeout=1500):
                    fallback.click()
                    self.page.wait_for_timeout(800)
                    return True
            except Exception:
                pass
        try:
            odd_el = self.page.locator(f".contenitoreSingolaQuota:has-text('{odd_str}')").first
            if odd_el.is_visible(timeout=1500):
                odd_el.click()
                self.page.wait_for_timeout(800)
                return True
        except Exception as exc:
            logger.warning(f"Quota @{odd_str} non cliccabile: {exc}")
        return False

    def add_match_selection(self, match_info: Dict[str, Any]) -> bool:
        """Esegue l'intero ciclo di ricerca e inserimento per una singola selezione."""
        home_team = match_info.get("home", "") or match_info.get("match", "").split(" vs ")[0]
        market = match_info.get("market", "1X2")
        pick = match_info.get("pick", "1")
        odd = match_info.get("netwin_odds") or match_info.get("real_odd") or match_info.get("odds") or match_info.get("odd")
        search_term = str(match_info.get("search") or home_team).strip() or home_team

        logger.info(f"Inserimento: {home_team} | Mercato: {market} | Esito: {pick} (@{odd})")

        if not self.search_match(search_term):
            return False

        self._row_team = home_team
        match = str(match_info.get("match") or "")
        away = str(match_info.get("away") or "")
        self._row_opponent = (
            away
            or (match.split(" vs ", 1)[1].strip() if " vs " in match else "")
        )
        if not self.click_match_row(home_team, opponent=self._row_opponent):
            # Retry: a volte la query casa nasconde la riga; cerca l'ospite
            if self._row_opponent and search_term.casefold() != self._row_opponent.casefold():
                logger.info(f"Retry ricerca con avversario '{self._row_opponent}'...")
                if self.search_match(self._row_opponent):
                    self.click_match_row(home_team, opponent=self._row_opponent)

        success = self.select_outcome(market=market, pick=pick, target_odd=odd)
        return success

    def _click_plain_multigol(self, action: NetwinMarketAction) -> bool:
        """Apre MultiGol, sceglie il range nel dropdown (es. 2/5) e clicca la quota SI."""
        if self.page is None or not action.multigol_range:
            return False
        opened = False
        for label in ("MultiGol", "Multigol", "Multi Gol", "MULTIGOL"):
            if self._click_visible_text(label):
                opened = True
                break
        if not opened and not self._click_tab("MULTIGOL|MultiGol"):
            return False
        row = self._event_row()
        if row is None:
            return False
        slash = action.multigol_range.replace("-", "/")
        toggle = row.locator("button.dropdown-toggle").first
        try:
            current = " ".join(toggle.inner_text().split()) if toggle.count() else ""
        except Exception:
            current = ""
        if toggle.count() and slash not in current and action.multigol_range not in current:
            toggle.click(timeout=3000)
            self.page.wait_for_timeout(400)
            menu = self.page.locator(".dropdown-menu.show")
            picked = False
            for opt in (slash, action.multigol_range, action.multigol_range.replace("-", " / ")):
                item = menu.get_by_text(opt, exact=True)
                if item.count() == 0:
                    item = menu.get_by_text(opt, exact=False)
                if item.count():
                    item.first.click(timeout=3000)
                    picked = True
                    self.page.wait_for_timeout(500)
                    break
            if not picked:
                return False
        # Quota SI del MultiGol: di solito l'unica (o la prima) .contenitoreSingolaQuota visibile in riga
        visible = []
        quotes = row.locator(".contenitoreSingolaQuota")
        for index in range(quotes.count()):
            quote = quotes.nth(index)
            try:
                if quote.is_visible():
                    visible.append(quote)
            except Exception:
                continue
        if not visible:
            return False
        visible[0].click(timeout=3000)
        self.page.wait_for_timeout(800)
        return True

    def _click_dc_multigol(self, action: NetwinMarketAction) -> bool:
        """Apre Combo 1X2 → DC+MG, sceglie il range (2/4) e clicca la quota della colonna."""
        if self.page is None or not action.combo_multigol_range:
            return False
        if not self._click_visible_text("Combo 1X2") or not self._click_visible_text("DC+MG"):
            return False
        token = re.sub(r"[^a-zA-Z0-9 ]", "", getattr(self, "_row_team", "")).split()
        opponent = re.sub(r"[^a-zA-Z0-9 ]", "", getattr(self, "_row_opponent", "")).split()
        rows = self.page.locator(".contenitoreRiga")
        if token:
            rows = rows.filter(has_text=token[0])
        if opponent:
            narrowed = None
            for word in sorted(opponent, key=len, reverse=True):
                candidate = rows.filter(has_text=word)
                if candidate.count():
                    narrowed = candidate
                    break
            if narrowed is None:
                return False
            rows = narrowed
        if rows.count() == 0:
            return False
        row = rows.first
        column = {"1X": 0, "X2": 1, "12": 2}[action.combo_result]
        toggles = row.locator("button.dropdown-toggle")
        if toggles.count() <= column:
            return False
        toggles.nth(column).click(timeout=3000)
        self.page.wait_for_timeout(400)
        label = action.combo_multigol_range.replace("-", "/")
        option = self.page.locator(".dropdown-menu.show").get_by_text(label, exact=True).first
        option.click(timeout=3000)
        self.page.wait_for_timeout(400)
        visible = []
        quotes = row.locator(".contenitoreSingolaQuota")
        for index in range(quotes.count()):
            quote = quotes.nth(index)
            try:
                if quote.is_visible():
                    visible.append(quote)
            except Exception:
                continue
        if len(visible) <= column:
            return False
        visible[column].click(timeout=3000)
        self.page.wait_for_timeout(800)
        return True

    def _click_result_ou(self, action: NetwinMarketAction) -> bool:
        """Apre Combo 1X2 → 1X2+U/O e clicca 1/X/2 + Over o Under sulla linea."""
        if (
            self.page is None
            or action.combo_ou_line is None
            or action.combo_result not in {"1", "X", "2"}
            or action.combo_ou_side not in {"OVER", "UNDER"}
        ):
            return False
        if not self._click_visible_text("Combo 1X2") or not self._click_visible_text("1X2 + U/O"):
            return False
        return self._click_ou_combo_slot(
            action.combo_result,
            action.combo_ou_side,
            action.combo_ou_line,
            slot_map={"1": 0, "X": 2, "2": 4},
        )

    def _click_dc_ou(self, action: NetwinMarketAction) -> bool:
        """Apre Doppia Chance + U/O e clicca 1X/X2/12 + Over o Under sulla linea."""
        if (
            self.page is None
            or action.combo_ou_line is None
            or action.combo_result not in {"1X", "X2", "12"}
            or action.combo_ou_side not in {"OVER", "UNDER"}
        ):
            return False
        opened = False
        for label in (
            "DC+U/O",
            "Doppia Chance + U/O",
            "Doppia Chance + Under/Over",
            "DC + U/O",
            "Combo 1X2",
        ):
            if self._click_visible_text(label):
                opened = True
                break
        if not opened:
            return False
        # Se siamo sul menu Combo 1X2, apri il sotto-tab DC+U/O
        for label in ("DC+U/O", "Doppia Chance + U/O", "Doppia Chance + Under/Over", "DC + U/O"):
            if self._click_visible_text(label):
                break
        return self._click_ou_combo_slot(
            action.combo_result,
            action.combo_ou_side,
            action.combo_ou_line,
            slot_map={"1X": 0, "X2": 2, "12": 4},
        )

    def _click_ou_combo_slot(
        self,
        result: str,
        side: str,
        line: float,
        *,
        slot_map: Dict[str, int],
    ) -> bool:
        row = self._event_row()
        if row is None:
            return False
        line_label = f"{line:g}"
        toggle = row.locator("button.dropdown-toggle").first
        try:
            current = " ".join(toggle.inner_text().split()) if toggle.count() else ""
        except Exception:
            current = ""
        if toggle.count() and line_label not in current:
            toggle.click(timeout=3000)
            self.page.wait_for_timeout(400)
            self.page.locator(".dropdown-menu.show").get_by_text(line_label, exact=True).first.click(timeout=3000)
            self.page.wait_for_timeout(400)
        slot = slot_map[result]
        if side == "OVER":
            slot += 1
        visible = []
        quotes = row.locator(".contenitoreSingolaQuota")
        for index in range(quotes.count()):
            quote = quotes.nth(index)
            try:
                if quote.is_visible():
                    visible.append(quote)
            except Exception:
                continue
        if len(visible) <= slot:
            return False
        visible[slot].click(timeout=3000)
        self.page.wait_for_timeout(800)
        return True

    def _event_row(self):
        token = re.sub(r"[^a-zA-Z0-9 ]", "", getattr(self, "_row_team", "")).split()
        opponent = re.sub(r"[^a-zA-Z0-9 ]", "", getattr(self, "_row_opponent", "")).split()
        rows = self.page.locator(".contenitoreRiga")
        if token:
            rows = rows.filter(has_text=token[0])
        if opponent:
            narrowed = None
            for word in sorted(opponent, key=len, reverse=True):
                candidate = rows.filter(has_text=word)
                if candidate.count():
                    narrowed = candidate
                    break
            if narrowed is not None:
                rows = narrowed
        if rows.count() == 0:
            return None
        return rows.first

    def _click_visible_text(self, label: str) -> bool:
        if self.page is None:
            return False
        nodes = self.page.get_by_text(label, exact=True)
        for index in range(nodes.count()):
            node = nodes.nth(index)
            try:
                if node.is_visible():
                    node.click()
                    self.page.wait_for_timeout(500)
                    return True
            except Exception:
                continue
        logger.warning(f"Etichetta Netwin '{label}' non visibile.")
        return False

    def _click_row_ou(self, pick_clean: str) -> bool:
        """Apre la linea nel menu della riga e clicca l'Under o l'Over visibile."""
        line = _ou_line(pick_clean)
        if line is None or self.page is None:
            return False
        token = re.sub(r"[^a-zA-Z0-9 ]", "", getattr(self, "_row_team", "")).split()
        opp_token = re.sub(r"[^a-zA-Z0-9 ]", "", getattr(self, "_row_opponent", "")).split()
        rows = self.page.locator(".contenitoreRiga")
        if token:
            rows = rows.filter(has_text=re.compile(token[0], re.I))
        if opp_token:
            narrowed = rows.filter(has_text=re.compile(opp_token[0], re.I))
            if narrowed.count():
                rows = narrowed
        if rows.count() == 0:
            return False
        row = None
        for i in range(rows.count()):
            cand = rows.nth(i)
            try:
                if not cand.is_visible():
                    continue
                if " ".join(cand.inner_text().split()).count(" / ") >= 2:
                    continue
                row = cand
                break
            except Exception:
                continue
        if row is None:
            row = rows.first
        toggle = row.locator("button.dropdown-toggle").first
        toggle.click(timeout=3000)
        label = f"{line:g}"
        option = self.page.locator(".dropdown-menu").get_by_text(label, exact=True).first
        option.click(timeout=3000)
        self.page.wait_for_timeout(400)
        visible = []
        quotes = row.locator(".contenitoreSingolaQuota")
        for index in range(quotes.count()):
            quote = quotes.nth(index)
            try:
                if quote.is_visible():
                    visible.append(quote)
            except Exception:
                continue
        slot = 6 if "UNDER" in pick_clean else 7
        if len(visible) <= slot:
            return False
        visible[slot].click(timeout=3000)
        logger.info(f"Quota Under/Over {pick_clean} selezionata sulla riga.")
        self.page.wait_for_timeout(800)
        return True

    def generate_booking_code(self, stake: float = 25.0) -> Dict[str, Any]:
        """
        Clicca su PRENOTA e cattura il Codice Prenotazione a 6 cifre dal box 'Prenotazioni effettuate'.
        """
        res = {"success": False, "booking_code": None, "error": None}
        try:
            # Imposta stake se l'input è visibile
            try:
                stake_input = self.page.locator("input[placeholder*='Importo'], input.stake-input, .cart-bets-total-stake input").first
                if stake_input.is_visible(timeout=1500):
                    stake_input.click()
                    stake_input.fill(f"{stake:.2f}")
                    self.page.keyboard.press("Tab")
                    self.page.wait_for_timeout(500)
            except Exception:
                pass

            prenota_btn = self.page.locator("button:has-text('PRENOTA')").first
            if not prenota_btn.is_visible(timeout=4000):
                res["error"] = "Pulsante PRENOTA non trovato nel carrello."
                return res

            prenota_btn.click()
            logger.info("Pulsante PRENOTA cliccato. Attesa generazione codice...")
            self.page.wait_for_timeout(2500)

            # Estrazione del codice dal box prenotazioni
            prenotazione_box = self.page.locator(":text-matches('Prenotazioni effettuate', 'i')").first
            if prenotazione_box.is_visible(timeout=5000):
                box_text = prenotazione_box.locator("xpath=..").inner_text()
                match = re.search(r'\b(\d{6})\b', box_text)
                if match:
                    code = match.group(1)
                    res["success"] = True
                    res["booking_code"] = code
                    logger.info(f"[OK] CODICE PRENOTAZIONE NETWIN GENERATO: {code}")

                    # Salva ricevuta JSON
                    log_file = RECEIPTS_DIR / f"netwin_booking_{code}.json"
                    with open(log_file, "w", encoding="utf-8") as f:
                        json.dump({
                            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "booking_code": code,
                            "stake": stake
                        }, f, indent=4)
                    return res

            # Fallback ricerca regex su tutta la pagina
            all_text = self.page.inner_text("body")
            matches = re.findall(r'\b(\d{6})\b', all_text)
            if matches:
                # Prende l'ultimo codice a 6 cifre apparso
                code = matches[-1]
                res["success"] = True
                res["booking_code"] = code
                logger.info(f"[OK] Codice trovato via fallback: {code}")
                return res

            res["error"] = "Codice a 6 cifre non rilevato dopo il click su PRENOTA."
        except Exception as e:
            res["error"] = str(e)
            logger.error(f"Eccezione durante generazione codice prenotazione: {e}")

        return res

    def build_ticket_and_book(
        self,
        selections: List[Dict[str, Any]],
        stake: float = 25.0,
        receipt_id: str | None = None,
    ) -> Dict[str, Any]:
        """
        Flusso completo:
        1. Apre Netwin
        2. Svuota il carrello
        3. Inserisce tutte le selezioni
        4. Clicca PRENOTA
        5. Restituisce il codice a 6 cifre
        """
        logger.info(f"Avvio compilazione multipla Netwin ({len(selections)} eventi)...")
        if not self.open_sportsbook():
            return {"success": False, "error": "Impossibile aprire il portale Netwin."}

        self.clear_betslip()

        added = 0
        for s in selections:
            ok = self.add_match_selection(s)
            if ok:
                added += 1
            self.page.wait_for_timeout(1000)

        logger.info(f"Eventi aggiunti al carrello: {added}/{len(selections)}")
        if added != len(selections):
            self.clear_betslip()
            self.close()
            return {
                "success": False,
                "error": f"Aggiunte {added}/{len(selections)} selezioni. Prenotazione non emessa.",
                "events_added": added,
                "total_events": len(selections),
            }

        # Genera codice prenotazione
        book_res = self.generate_booking_code(stake=stake)
        book_res["events_added"] = added
        book_res["total_events"] = len(selections)
        book_res["stake"] = stake
        code = book_res.get("booking_code")
        if receipt_id and code and self.page is not None and not self.page.is_closed():
            shot = RECEIPTS_DIR / f"prenotazione_{receipt_id}_{code}.png"
            self.page.screenshot(path=str(shot), full_page=True)
            book_res["screenshot"] = str(shot)

        self.close()
        return book_res
