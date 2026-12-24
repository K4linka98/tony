"""Automação do navegador com Playwright (Chromium com perfil persistente).

O perfil fica em ~/.tony/browser-profile, então logins feitos pelo usuário
continuam valendo entre um comando e outro.
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from datetime import datetime
from typing import Any

from tony import page_scripts as js
from tony.config import PAGE_TIMEOUT_MS, Settings
from tony.errors import TonyError
from tony.log import get_logger
from tony.sites import SITES

LOG = get_logger("browser")
CLICK_TIMEOUT_MS = 6_000
RESULT_POLLS = 12
NAV_RETRIES = 3
# Erros de rede passageiros: vale a pena tentar de novo em vez de desistir.
TRANSIENT_NET_ERRORS = ("ERR_NETWORK_CHANGED", "ERR_CONNECTION_RESET", "ERR_CONNECTION_CLOSED", "ERR_TIMED_OUT",
                        "ERR_INTERNET_DISCONNECTED", "ERR_NETWORK_IO_SUSPENDED", "ERR_CONNECTION_TIMED_OUT",
                        "ERR_HTTP2_PROTOCOL_ERROR", "ERR_QUIC_PROTOCOL_ERROR", "ERR_EMPTY_RESPONSE")
# Sem janela (headless), o navegador se apresenta como um Chrome comum: muitos sites bloqueiam "HeadlessChrome".
HEADLESS_SAFE_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36")
# Nomes de tecla do Tony -> nomes que o Playwright entende.
PLAYWRIGHT_KEYS = {
    "ctrl": "Control", "alt": "Alt", "altgr": "AltGraph", "shift": "Shift", "super": "Meta", "command": "Meta",
    "enter": "Enter", "tab": "Tab", "escape": "Escape", "space": "Space", "backspace": "Backspace",
    "delete": "Delete", "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
    "home": "Home", "end": "End", "pageup": "PageUp", "pagedown": "PageDown",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
}


# Variações da URL para tentar se a primeira falhar (com www, com http).
def _url_variants(url: str) -> list[str]:
    """https://x.com -> [https://x.com, https://www.x.com, http://x.com] (sem repetir)."""
    match = re.match(r"^(https?)://(www\.)?([^/]+)(.*)$", url, re.I)
    if not match or re.fullmatch(r"[\d.:]+|localhost(?::\d+)?", match.group(3)):
        return [url]
    scheme, www, host, rest = match.groups()
    variants = [url, f"{scheme}://{host}{rest}" if www else f"{scheme}://www.{host}{rest}",
                f"http://{'www.' if www else ''}{host}{rest}"]
    return list(dict.fromkeys(variants))


def _install_chromium() -> None:
    LOG.warning("Chromium do Playwright ausente — instalando automaticamente")
    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=False, timeout=900)


# Controla um Chromium com perfil próprio (~/.tony/browser): logins e cookies continuam entre usos.
# Quase tudo é "async": o Playwright espera a página sem travar o resto do Tony.
class Browser:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pw = None
        self._context = None
        self._page = None

    # ------------------------------------------------------------ ciclo de vida
    @property
    def is_open(self) -> bool:
        return self._page is not None and not self._page.is_closed()

    async def page(self):
        if self.is_open:
            return self._page
        if self._context is not None:
            live = [p for p in self._context.pages if not p.is_closed()]
            if live:
                self._page = live[-1]
                return self._page
            await self.close()
        await self._launch()
        return self._page

    # Abre o Chromium. Se ele ainda não foi baixado, baixa uma vez e tenta de novo.
    async def _launch(self, retry: bool = True) -> None:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise TonyError("Playwright não instalado.", "Rode `tony doctor --fix`.") from exc
        self._pw = await async_playwright().start()
        self.settings.browser_profile.mkdir(parents=True, exist_ok=True)
        options: dict[str, Any] = {
            "headless": self.settings.headless,
            "no_viewport": True,
            "args": ["--start-maximized", "--autoplay-policy=no-user-gesture-required",
                     "--disable-blink-features=AutomationControlled"],
        }
        if self.settings.headless:  # sites bloqueiam "HeadlessChrome" no user-agent
            options["user_agent"] = HEADLESS_SAFE_UA
            options["viewport"] = {"width": 1366, "height": 768}
            options.pop("no_viewport")
        try:
            self._context = await self._pw.chromium.launch_persistent_context(
                str(self.settings.browser_profile), **options)
        except Exception as exc:
            await self._pw.stop()
            self._pw = None
            if retry and "Executable doesn't exist" in str(exc):
                await asyncio.to_thread(_install_chromium)
                await self._launch(retry=False)
                return
            raise
        self._context.set_default_timeout(PAGE_TIMEOUT_MS)
        self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()
        LOG.info("Navegador iniciado")

    async def close(self) -> dict[str, Any]:
        for closer in (self._context, self._pw):
            if closer is None:
                continue
            try:
                await (closer.close() if closer is self._context else closer.stop())
            except Exception as exc:  # já fechado pelo usuário
                LOG.info("Ignorando erro ao fechar: %s", exc)
        self._pw = self._context = self._page = None
        return {"closed": True}

    # ------------------------------------------------------------ utilidades
    def _stamp(self) -> str:
        return datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]

    def save_json(self, data: Any, name: str) -> str:
        path = self.settings.data_dir / f"{name}_{self._stamp()}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path)

    async def _info(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        page = await self.page()
        info: dict[str, Any] = {"url": page.url, "title": await page.title()}
        try:
            if await page.evaluate(js.CAPTCHA_CHECK):
                info["warning"] = ("O site pediu verificação de robô (captcha). Peça ao usuário para resolver "
                                   "na janela do navegador e depois continue.")
        except Exception:
            pass
        if self.settings.screenshot_on_action:
            info["screenshot"] = await self.screenshot(name="auto")
        return {**info, **(extra or {})}

    # Fecha avisos de cookies clicando em botões tipo "Aceitar".
    async def _dismiss_cookies(self) -> None:
        page = await self.page()
        for text in js.COOKIE_TEXTS:
            button = page.get_by_role("button", name=text, exact=True)
            try:
                if await button.count() and await button.first.is_visible():
                    await button.first.click(timeout=1_500)
                    return
            except Exception:
                continue

    # ------------------------------------------------------------ navegação
    # Abre a URL tentando de novo em erros passageiros e com as variações de _url_variants.
    async def navigate(self, url: str) -> dict[str, Any]:
        """Abre a URL resistindo a rede instável: tenta de novo e tenta variações (www, http)."""
        page = await self.page()
        last_error: Exception | None = None
        for attempt, candidate in enumerate(_url_variants(url)):
            for retry in range(NAV_RETRIES):
                try:
                    await page.goto(candidate, wait_until="domcontentloaded")
                    await self._dismiss_cookies()
                    info = await self._info()
                    if attempt:
                        info["note"] = f"Abri por {candidate} (o endereço original falhou)."
                    return info
                except Exception as exc:  # noqa: BLE001 — decide abaixo se tenta de novo
                    text = str(exc)
                    if "Timeout" in text:
                        LOG.warning("Página lenta, seguindo mesmo assim: %s", candidate)
                        await self._dismiss_cookies()
                        return await self._info()
                    last_error = exc
                    if any(code in text for code in TRANSIENT_NET_ERRORS):
                        LOG.warning("Rede oscilou (%s), tentando de novo: %s", text.split()[0], candidate)
                        await page.wait_for_timeout(1500 * (retry + 1))
                        continue
                    break  # erro definitivo nesta variação: tenta a próxima
        raise last_error if last_error else TonyError(f"Não consegui abrir {url}.", "Confira o endereço.")

    async def search(self, query: str, site_key: str) -> dict[str, Any]:
        site = next((s for s in SITES if s.key == site_key), SITES[0])
        result = await self.navigate(site.search_url(query))
        results = await self.result_links()
        return {**result, "query": query, "site": site.key, "results": results[:10]}

    # Links dos resultados da busca. Espera um pouco, porque alguns sites montam a lista com JavaScript.
    async def result_links(self) -> list[dict[str, str]]:
        """Resultados da busca atual. Sites como GitHub/YouTube montam a lista via JS, então espera até ~6s."""
        page = await self.page()
        links: list[dict[str, str]] = []
        for _ in range(RESULT_POLLS):
            await page.wait_for_timeout(500)
            links = await page.evaluate(js.RESULT_LINKS, "")
            if links and await page.evaluate("() => window.__tonySiteMatched"):
                return links
        return links

    async def youtube_play(self, query: str) -> dict[str, Any]:
        await self.search(query, "youtube")
        page = await self.page()
        try:
            await page.wait_for_selector('a#video-title[href*="/watch"], a#video-title-link', timeout=10_000)
        except Exception:
            pass
        results = [r for r in await self.result_links() if "/watch" in r["href"] and "list=" not in r["href"]]
        if not results:
            raise TonyError(f"Nenhum vídeo encontrado para '{query}'.", "Tente outra busca ou `tony \"lê os links\"`.")
        await page.goto(results[0]["href"], wait_until="domcontentloaded")
        await self._dismiss_cookies()
        await page.wait_for_timeout(2_000)
        playing = await page.evaluate("() => { const v = document.querySelector('video'); "
                                      "if (v && v.paused) { v.play().catch(() => {}); } return !!v && !v.paused; }")
        return await self._info({"query": query, "video": results[0], "playing": playing})

    async def _history(self, step: int) -> dict[str, Any]:
        page = await self.page()
        try:
            if step < 0:
                await page.go_back(wait_until="commit")
            else:
                await page.go_forward(wait_until="commit")
        except Exception as exc:
            # páginas como a do Google trocam a URL via JS e o Chromium relata ERR_ABORTED,
            # mesmo tendo navegado. Só é erro de verdade se não for isso.
            if "ERR_ABORTED" not in str(exc):
                raise
        await page.wait_for_timeout(800)
        return await self._info()

    async def back(self) -> dict[str, Any]:
        return await self._history(-1)

    async def forward(self) -> dict[str, Any]:
        return await self._history(+1)

    async def reload(self) -> dict[str, Any]:
        await (await self.page()).reload()
        return await self._info()

    async def new_tab(self, url: str | None) -> dict[str, Any]:
        await self.page()
        self._page = await self._context.new_page()
        if url:
            return await self.navigate(url)
        return {"new_tab": True}

    async def close_tab(self) -> dict[str, Any]:
        page = await self.page()
        await page.close()
        self._page = None
        return {"closed_tab": True}

    async def page_info(self) -> dict[str, Any]:
        if not self.is_open:
            return {"browser_open": False}
        return await self._info({"browser_open": True})

    # ------------------------------------------------------------ interação
    # Tenta vários jeitos de achar o elemento (texto, botão, link) e clica no primeiro visível.
    async def _click_first(self, candidates, description: str) -> dict[str, Any]:
        for locator in candidates:
            try:
                if await locator.count() == 0:
                    continue
                target = locator.first
                if not await target.is_visible():
                    continue
                await target.click(timeout=CLICK_TIMEOUT_MS)
                await (await self.page()).wait_for_timeout(500)
                return await self._info({"clicked": description})
            except Exception as exc:
                LOG.info("Tentativa de clique falhou (%s): %s", description, exc)
        raise TonyError(
            f"Não achei '{description}' na página.",
            "Rode `tony \"lê os botões\"` ou `tony \"lê os links\"` e use o texto exato que aparece.",
        )

    async def click_text(self, text: str, role: str | None) -> dict[str, Any]:
        page = await self.page()
        if role:
            candidates = [page.get_by_role(role, name=text, exact=True), page.get_by_role(role, name=text)]
        else:
            candidates = [
                page.get_by_role("button", name=text, exact=True),
                page.get_by_role("link", name=text, exact=True),
                page.get_by_role("button", name=text),
                page.get_by_role("link", name=text),
                page.get_by_text(text, exact=True),
                page.get_by_text(text),
                page.get_by_label(text),
                page.get_by_title(text),
            ]
        return await self._click_first(candidates, text)

    async def click_selector(self, selector: str) -> dict[str, Any]:
        page = await self.page()
        return await self._click_first([page.locator(selector)], selector)

    async def click_nth(self, n: int, what: str) -> dict[str, Any]:
        page = await self.page()
        if await page.evaluate(js.CAPTCHA_CHECK):
            raise TonyError("O site está pedindo verificação de robô (captcha), não há resultados para clicar.",
                            "Peça ao usuário para resolver a verificação na janela do navegador e repita.")
        results = await self.result_links()
        if not results:
            raise TonyError("Não encontrei resultados nesta página.", "Faça uma busca antes ou rode `tony \"lê os links\"`.")
        index = len(results) - 1 if n == -1 else n - 1
        if index >= len(results):
            raise TonyError(f"Só há {len(results)} resultados.", "Escolha um número menor.")
        chosen = results[index]
        handle = await page.evaluate_handle("(i) => window.__tonyResults[i]", index)
        try:
            await handle.as_element().click(timeout=CLICK_TIMEOUT_MS)
        except Exception:
            await page.goto(chosen["href"], wait_until="domcontentloaded")
        await page.wait_for_timeout(1_000)
        return await self._info({"clicked": chosen})

    # Acha um campo de digitação pelo rótulo, placeholder ou nome.
    async def _find_field(self, field: str | None):
        page = await self.page()
        if field:
            candidates = [
                page.get_by_label(field),
                page.get_by_placeholder(field),
                page.get_by_role("textbox", name=field),
                page.get_by_role("searchbox", name=field),
                page.get_by_role("combobox", name=field),
            ]
        else:
            focused = page.locator("*:focus")
            candidates = [
                focused.locator("xpath=self::input | self::textarea | self::*[@contenteditable='true']"),
                page.locator("input[type=search], input[name=q], input[name=search_query]"),
                page.get_by_role("searchbox"),
                page.locator("textarea, input[type=text], input:not([type]), [contenteditable=true]"),
            ]
        for locator in candidates:
            try:
                if await locator.count() and await locator.first.is_visible():
                    return locator.first
            except Exception:
                continue
        raise TonyError(
            f"Não achei o campo '{field or 'de texto'}'.",
            "Rode `tony \"lê os formulários\"` para ver os nomes dos campos.",
        )

    async def type_text(self, text: str, field: str | None) -> dict[str, Any]:
        target = await self._find_field(field)
        try:
            await target.fill(text, timeout=CLICK_TIMEOUT_MS)
        except Exception:
            await target.click(timeout=CLICK_TIMEOUT_MS)
            await (await self.page()).keyboard.type(text, delay=20)
        return await self._info({"typed": text, "field": field})

    async def press_keys(self, keys: list[str]) -> dict[str, Any]:
        combo = "+".join(PLAYWRIGHT_KEYS.get(k, k) for k in keys)
        page = await self.page()
        await page.keyboard.press(combo)
        await page.wait_for_timeout(500)
        return await self._info({"pressed": combo})

    async def scroll(self, direction: str, times: int) -> dict[str, Any]:
        page = await self.page()
        scripts = {
            "down": "window.scrollBy(0, window.innerHeight * 0.85)",
            "up": "window.scrollBy(0, -window.innerHeight * 0.85)",
            "bottom": "window.scrollTo(0, document.body.scrollHeight)",
            "top": "window.scrollTo(0, 0)",
        }
        for _ in range(max(1, min(times, 50))):
            await page.evaluate(scripts.get(direction, scripts["down"]))
            await page.wait_for_timeout(300)
        return {"scrolled": direction, "times": times}

    # ------------------------------------------------------------ leitura
    async def screenshot(self, name: str = "print") -> str:
        page = await self.page()
        path = self.settings.screenshots_dir / f"{name}_{self._stamp()}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(path), full_page=False)
        return str(path)

    # Texto da página (cortado) para a IA ler.
    async def read(self, kind: str) -> dict[str, Any]:
        page = await self.page()
        scripts = {
            "read_text": ("text", js.TEXT), "read_links": ("links", js.LINKS),
            "read_buttons": ("buttons", js.BUTTONS), "read_forms": ("fields", js.FORMS),
            "read_images": ("images", js.IMAGES), "read_tables": ("tables", js.TABLES),
            "read_accessibility": ("elements", js.ARIA),
        }
        if kind == "read_page":
            data = {key: await page.evaluate(script) for key, script in
                    (scripts["read_text"], scripts["read_links"], scripts["read_buttons"], scripts["read_forms"])}
            full = {"url": page.url, "title": await page.title(), **data}
            saved = self.save_json(full, "read_page")
            return {**full, "text": data["text"][:4000], "links": data["links"][:40],
                    "buttons": data["buttons"][:30], "saved_to": saved}
        key, script = scripts[kind]
        data = await page.evaluate(script)
        saved = self.save_json(data, kind)
        return {"url": page.url, key: data, "saved_to": saved}

    # Extrai tabelas/links/formulários e salva em JSON.
    async def extract(self, selector: str) -> dict[str, Any]:
        page = await self.page()
        values = await page.locator(selector).all_inner_texts()
        values = [v.strip() for v in values if v.strip()][:200]
        return {"selector": selector, "count": len(values), "values": values,
                "saved_to": self.save_json(values, "extract")}

    async def ocr(self) -> dict[str, Any]:
        try:
            import pytesseract
            from PIL import Image
        except ImportError as exc:
            raise TonyError("OCR não instalado.", "Rode `tony doctor --fix` (e instale o tesseract-ocr no sistema).") from exc
        path = await self.screenshot("ocr")
        from tony.screen import ocr_langs

        text = await asyncio.to_thread(pytesseract.image_to_string, Image.open(path), lang=ocr_langs())
        return {"screenshot": path, "text": text.strip()[:20000]}

