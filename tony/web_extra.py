"""Ações extras de web: baixar arquivos, salvar página (PDF/MHTML), selecionar opção, enviar arquivo, passar o
mouse, listar e trocar abas. Usa o navegador persistente do Tony (`Browser`)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlparse

from tony.errors import TonyError
from tony.files import special_dir
from tony.system import resolve_path

if TYPE_CHECKING:
    from tony.browser import Browser

DOWNLOAD_TIMEOUT_MS = 120_000
# Caracteres permitidos em nomes de arquivo; o resto vira "_" (evita nomes que quebram o sistema).
SAFE_NAME = re.compile(r"[^\w.\- ()\[\]]+", re.UNICODE)


def downloads_dir() -> Path:
    folder = special_dir("downloads") or Path.home() / "Downloads"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# Se o arquivo já existe, cria "nome (1).pdf", "nome (2).pdf"... em vez de sobrescrever.
def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise TonyError(f"Muitos arquivos com o nome {path.name}.", "Limpe a pasta de downloads.")


def _safe_name(name: str, fallback: str = "download") -> str:
    name = SAFE_NAME.sub("_", unquote(name)).strip(" ._")
    return name[:150] or fallback


# Baixa um arquivo pela URL (com os cookies do navegador) ou clicando no link/botão com aquele texto.
async def download(b: "Browser", target: str, folder: str | None, cwd: str | None) -> dict[str, Any]:
    """`target` é uma URL (baixa direto, com os cookies do navegador) ou o texto de um link/botão a clicar."""
    dest_dir = resolve_path(folder, cwd) if folder else downloads_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    page = await b.page()
    if re.match(r"^https?://", target, re.I):
        response = await page.context.request.get(target, timeout=DOWNLOAD_TIMEOUT_MS)
        if not response.ok:
            raise TonyError(f"O site respondeu {response.status} ao baixar {target}.", "Confira o link.")
        disposition = response.headers.get("content-disposition", "")
        match = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disposition, re.I)
        name = _safe_name(match.group(1) if match else Path(urlparse(target).path).name)
        path = _unique(dest_dir / name)
        path.write_bytes(await response.body())
    else:
        locator = None
        for candidate in (page.get_by_role("link", name=target), page.get_by_role("button", name=target),
                          page.get_by_text(target)):
            if await candidate.count() > 0:
                locator = candidate.first
                break
        if locator is None:
            raise TonyError(f"Não achei '{target}' para baixar.", 'Rode `tony "lê os links"` e use o texto exato.')
        async with page.expect_download(timeout=DOWNLOAD_TIMEOUT_MS) as info:
            await locator.click()
        dl = await info.value
        path = _unique(dest_dir / _safe_name(dl.suggested_filename))
        await dl.save_as(path)
    return {"downloaded": str(path), "bytes": path.stat().st_size}


# Salva a página aberta em PDF ou MHTML (página completa que abre sem internet).
async def save_page(b: "Browser", fmt: str, name: str | None, cwd: str | None) -> dict[str, Any]:
    """Salva a página atual em PDF (padrão) ou MHTML (página completa, abre offline)."""
    page = await b.page()
    title = _safe_name(name or await page.title() or "pagina", "pagina")
    folder = downloads_dir()
    if fmt == "pdf":
        cdp = await page.context.new_cdp_session(page)
        try:
            data = await cdp.send("Page.printToPDF", {"printBackground": True})
        finally:
            await cdp.detach()
        import base64

        path = _unique(folder / f"{title}.pdf")
        path.write_bytes(base64.b64decode(data["data"]))
    else:
        cdp = await page.context.new_cdp_session(page)
        try:
            data = await cdp.send("Page.captureSnapshot", {"format": "mhtml"})
        finally:
            await cdp.detach()
        path = _unique(folder / f"{title}.mhtml")
        path.write_text(data["data"], encoding="utf-8")
    return {"saved": str(path), "format": fmt, "url": page.url}


# Escolhe uma opção numa lista (<select>) da página, achando o campo pelo nome.
async def select_option(b: "Browser", option: str, field: str | None) -> dict[str, Any]:
    page = await b.page()
    selects = page.locator("select")
    if field:
        labelled = page.get_by_label(field)
        if await labelled.count() > 0:
            selects = labelled
    if await selects.count() == 0:
        raise TonyError("Não achei lista de opções (select) na página.", 'Rode `tony "lê os formulários"`.')
    for i in range(await selects.count()):
        select = selects.nth(i)
        if not await select.is_visible():
            continue
        for how in ({"label": option}, {"value": option}):
            try:
                await select.select_option(**how, timeout=3000)
                return await b._info({"selected": option})
            except Exception:  # noqa: BLE001 — tenta o próximo jeito/lista
                continue
    raise TonyError(f"Não achei a opção '{option}'.", 'Rode `tony "lê os formulários"` para ver as opções.')


# Envia um arquivo do PC num campo de upload da página.
async def upload(b: "Browser", file_text: str, cwd: str | None) -> dict[str, Any]:
    path = special_dir(file_text) or resolve_path(file_text, cwd)
    if not path.is_file():
        raise TonyError(f"Arquivo não encontrado: {path}", 'Procure com tony "procura o arquivo <nome>".')
    page = await b.page()
    inputs = page.locator("input[type=file]")
    if await inputs.count() > 0:
        await inputs.first.set_input_files(str(path))
        return await b._info({"uploaded": str(path)})
    raise TonyError("Não achei campo de envio de arquivo na página.",
                    'Clique no botão de enviar primeiro (tony "clica em Enviar arquivo") e tente de novo.')


async def hover(b: "Browser", text: str) -> dict[str, Any]:
    page = await b.page()
    for locator in (page.get_by_role("link", name=text), page.get_by_role("button", name=text), page.get_by_text(text)):
        if await locator.count() > 0 and await locator.first.is_visible():
            await locator.first.hover(timeout=5000)
            await page.wait_for_timeout(500)
            return await b._info({"hovered": text})
    raise TonyError(f"Não achei '{text}' na página.", 'Rode `tony "lê a tela"` e use o texto exato.')


async def list_tabs(b: "Browser") -> dict[str, Any]:
    await b.page()
    tabs = [{"n": i + 1, "title": await p.title(), "url": p.url} for i, p in enumerate(b._context.pages)]
    return {"tabs": tabs}


async def switch_tab(b: "Browser", n: int) -> dict[str, Any]:
    await b.page()
    pages = b._context.pages
    if not 1 <= n <= len(pages) and n != -1:
        raise TonyError(f"Não existe a aba {n} (há {len(pages)}).", 'Veja as abas com tony "lista as abas".')
    b._page = pages[n - 1] if n != -1 else pages[-1]
    await b._page.bring_to_front()
    return await b._info({"tab": pages.index(b._page) + 1})


SPEED_SITE = "https://fast.com/"
SPEED_SITE_TIMEOUT_S = 90


# Abre o fast.com no navegador do Tony e lê os números como uma pessoa leria.
async def site_speed_test(b: "Browser") -> dict[str, Any]:
    """Mede a internet pelo site fast.com (download, upload e atraso), como uma pessoa faria."""
    page = await b.page()
    await page.goto(SPEED_SITE, wait_until="domcontentloaded")
    await page.wait_for_selector("#speed-value.succeeded", timeout=SPEED_SITE_TIMEOUT_S * 1000)
    try:
        await page.click("#show-more-details-link", timeout=5000)
        await page.wait_for_selector("#upload-value.succeeded", timeout=SPEED_SITE_TIMEOUT_S * 1000)
    except Exception:  # noqa: BLE001 — upload é opcional
        pass

    async def value(selector: str) -> str | None:
        loc = page.locator(selector)
        return (await loc.first.inner_text()).strip() if await loc.count() else None

    def mbps(number: str | None, unit: str | None) -> float | None:
        try:
            n = float((number or "").replace(",", "."))
        except ValueError:
            return None
        return round(n * 1000, 1) if (unit or "").lower().startswith("g") else round(n / 1000, 2) if (unit or "").lower().startswith("k") else n

    return {"site": SPEED_SITE,
            "download_mbps": mbps(await value("#speed-value"), await value("#speed-units")),
            "upload_mbps": mbps(await value("#upload-value"), await value("#upload-units")),
            "latency_ms": await value("#latency-value"),
            "latency_under_load_ms": await value("#bufferbloat-value")}
