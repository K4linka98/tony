"""Motor: recebe uma frase, interpreta e executa os passos em ordem.

- Para no primeiro passo que falhar (os seguintes costumam depender dele).
- Todo erro vai para ~/.tony/logs/errors.jsonl com uma dica de correção,
  que a IA consulta com `tony erros`.
"""

from __future__ import annotations

import asyncio
import json
import traceback
from datetime import datetime
from typing import Any

# Cada módulo abaixo é uma "área" do Tony (rede, arquivos, jogos, tela...).
# O motor não sabe fazer nada sozinho: ele só decide QUAL módulo chamar.
from tony import (
    activated,
    app_study,
    desktop,
    everyday,
    files,
    games,
    kaspersky,
    knowledge,
    mc_build,
    mc_play,
    mc_scan,
    mc_survival,
    mc_world,
    netboost,
    netfix,
    network,
    screen,
    system,
    vision,
    web_extra,
    window_bg,
)
from tony.browser import Browser
from tony.config import Settings, load_settings
from tony.errors import TonyError, hint_for
from tony.log import get_logger
from tony.parser import Action, parse

# Logger: escreve no arquivo de log do Tony (nunca use print, que sujaria a resposta em JSON).
LOG = get_logger("engine")

# Frases de exemplo mostradas em "tony ajuda" e quando o Tony não entende uma frase.
HELP_EXAMPLES = [
    "abre o youtube", "busca notebook gamer no mercado livre", "toca lofi no youtube",
    "clica no primeiro resultado", "clica no botão Comprar", "digita \"olá\" no campo busca e aperta enter",
    "lê a tela", "mostra os links", "rola pra baixo", "tira um print", "volta", "fecha o navegador",
    "abre o vscode", "abre o terminal", "executa \"git status\"", "aperta ctrl+shift+t",
    "digita \"texto\" no desktop", "foca a janela Firefox", "cria o arquivo \"notas.txt\" com \"oi\"",
    "lê o arquivo notas.txt", "lista os arquivos da pasta ~/Downloads", "espera 3 segundos",
    "procura o arquivo relatorio no pc todo", "procura o texto \"senha\" na pasta documentos",
    "copia notas.txt para a pasta documentos", "apaga o arquivo velho.txt (vai para a lixeira)",
    "compacta a pasta Projetos", "descompacta fotos.zip", "quanto espaço tem no disco",
    "mostra os maiores arquivos da pasta downloads", "mostra os arquivos recentes",
    "a internet está funcionando?", "qual é o meu ip", "testa a velocidade da internet", "pinga google.com",
    "o site g1.globo.com está no ar?", "lista as redes wifi", "quais dispositivos estão na rede",
    "baixa https://site.com/arquivo.pdf", "salva a página em pdf", "seleciona Brasil no campo País",
    "envia o arquivo ~/foto.jpg", "lista as abas", "vai para a aba 2",
    "diagnostica a rede", "ativa o boost de rede no wifi", "ativa o boost de rede no cabo", "reverte o boost da rede", "acelera os downloads",
    "a internet não funciona nessa rede", "o site meucurso.com.br não abre", "conserta a internet",
    "faz login no wifi", "faz login no wifi para abrir meucurso.com.br",
    "desfaz o conserto da rede", "o que o tony ativou", "reverte tudo",
    "aumenta o volume", "coloca o volume em 30", "muta o som", "que horas são", "fecha o spotify",
    "aprende os programas do pc", "joga minecraft", "anda pra frente 3 segundos", "pula", "minera 4 segundos",
    "olha pra direita", "seleciona o slot 2", "abre o inventário",
    "analisa a tela", "clica em \"Um jogador\" na tela", "espera aparecer \"Criar novo mundo\"",
    "analisa o minecraft", "estuda o gimp", "entra no minecraft e pega diamante num mundo novo",
    "onde tem diamante no minecraft", "onde estou no minecraft", "usa o comando \"/time set day\" no minecraft",
    "libera o teclado", "o teclado do tony não funciona",
]
# Verbos que sozinhos não dizem nada ("abre" o quê?). Servem para dar uma dica melhor no erro.
LONE_VERBS = {"abre", "abra", "abrir", "busca", "pesquisa", "procura", "clica", "digita", "toca", "fecha", "vai"}
DESKTOP_READERS = {"read_page", "read_text", "ocr"}  # sem navegador, lê a tela do computador
PAGE_READERS = {"read_page", "read_text", "read_links", "read_buttons", "read_forms", "read_images",
                "read_tables", "read_accessibility"}
# Ações que só fazem sentido com um site aberto no navegador do Tony.
NEEDS_PAGE = {"click_text", "click_selector", "click_nth", "scroll", "back", "forward", "reload", "close_tab",
              "read_page", "read_text", "read_links", "read_buttons", "read_forms", "read_images",
              "read_tables", "read_accessibility", "extract", "ocr", "save_page", "select_option", "upload",
              "hover", "list_tabs", "switch_tab"}


# Espera um texto aparecer na tela do PC (via OCR). Se não aparecer, vira um erro com dica.
def _screen_wait(text: str, seconds: float) -> dict[str, Any]:
    found = screen.wait_text((text,), seconds)
    if found is None:
        raise TonyError(f"'{text}' não apareceu na tela em {seconds:.0f} s.", 'Veja o que está na tela: tony "analisa a tela"')
    return {"appeared": found}


# Diferença em porcentagem entre antes e depois, ex.: " (+25%)". Vazio se faltar algum número.
def _pct(before: float | None, after: float | None) -> str:
    return f" ({(after - before) / before * 100:+.0f}%)" if before and after else ""


def _speed_summary(before: dict[str, Any], after: dict[str, Any]) -> str:
    """Resumo legível do antes/depois medido no fast.com."""
    down = f"Download: {before['download_mbps']} → {after['download_mbps']} Mbps" + _pct(before["download_mbps"], after["download_mbps"])
    up = f"Upload: {before['upload_mbps']} → {after['upload_mbps']} Mbps" + _pct(before["upload_mbps"], after["upload_mbps"])
    lat = f"Atraso: {before['latency_ms']} → {after['latency_ms']} ms; com carga: {before['latency_under_load_ms']} → {after['latency_under_load_ms']} ms"
    return f"{down} | {up} | {lat} (medido no fast.com)"


# Tabela "nome da ação -> função" para arquivos e rede.
# Cada valor é um lambda: a função só RODA quando o motor escolhe aquela ação
# (montar o dicionário não executa nada).
def _files_and_network(kind: str, p: dict[str, Any], cwd: str | None) -> dict[str, Any]:
    """Ações de arquivos avançados e de rede (rodam fora do loop async)."""
    def roots():
        return files.search_roots(p.get("whole_pc", False), p.get("root"), cwd)

    return {
        "find_files": lambda: files.find_files(p["name"], roots(), p.get("folders", False)),
        "grep_files": lambda: files.grep(p["text"], roots()),
        "copy_file": lambda: files.copy(p["src"], p["dst"], cwd),
        "move_file": lambda: files.move(p["src"], p["dst"], cwd),
        "rename_file": lambda: files.rename(p["src"], p["dst"], cwd),
        "trash": lambda: files.trash(p["path"], cwd),
        "compress": lambda: files.compress(p["src"], p.get("dst"), cwd),
        "extract_archive": lambda: files.extract(p["src"], p.get("dst"), cwd),
        "file_info": lambda: files.info(p["path"], cwd),
        "disk_usage": files.disk_usage,
        "largest_files": lambda: files.largest(p.get("root"), cwd),
        "recent_files": lambda: files.recent(p.get("hours", 24), p.get("root"), cwd),
        "net_status": network.status, "net_speed": network.speed_test,
        "ping": lambda: network.ping(p["host"]), "site_check": lambda: network.site_check(p["url"]),
        "dns_lookup": lambda: network.dns_lookup(p["host"]), "wifi_list": network.wifi_list,
        "wifi_connect": lambda: network.wifi_connect(p["ssid"], p.get("password")),
        "net_devices": network.devices, "open_ports": network.open_ports,
        "net_diagnose": netboost.diagnose,  "net_revert": netboost.revert,
        "net_troubleshoot": lambda: netfix.troubleshoot(p.get("sites")),
        "net_fix": netfix.fix, "net_fix_revert": netfix.revert,
        "net_mirrors": netboost.faster_downloads, "downloads_revert": netboost.revert_downloads,
        "list_activated": activated.list_activated, "revert_all": activated.revert_all,
    }


# O motor. Uma instância vive enquanto o servidor/CLI estiver rodando e guarda o navegador aberto.
class Engine:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.browser = Browser(settings)
        # Trava: garante que só UMA frase rode por vez (duas frases mexendo no mouse ao mesmo tempo dariam caos).
        self._lock = asyncio.Lock()

    # Ponto de entrada: frase -> lista de ações (parse) -> executa uma a uma.
    # Para no primeiro erro, porque os passos seguintes costumam depender do anterior.
    async def run(self, phrase: str, cwd: str | None = None) -> dict[str, Any]:
        async with self._lock:
            actions = parse(phrase)
            if not actions:
                return {"phrase": phrase, "ok": False, "steps": [],
                        "error": "Frase vazia.", "hint": "Ex.: tony \"abre o youtube\""}
            steps: list[dict[str, Any]] = []
            for action in actions:
                step = await self._run_action(action, cwd, phrase)
                steps.append(step)
                if not step["ok"]:
                    break
            ok = all(s["ok"] for s in steps) and len(steps) == len(actions)
            # Passos que nem chegaram a rodar (por causa do erro) vão em "skipped", para a IA saber.
            skipped = [a.source for a in actions[len(steps):]]
            result: dict[str, Any] = {"phrase": phrase, "ok": ok, "steps": steps}
            if skipped:
                result["skipped"] = skipped
            return result

    # Roda UMA ação e transforma qualquer exceção numa resposta {ok: false, error, hint}.
    # Assim o Tony nunca "quebra": a IA sempre recebe um JSON explicando o que houve.
    async def _run_action(self, action: Action, cwd: str | None, phrase: str) -> dict[str, Any]:
        base = {"step": action.source, "action": action.kind, "params": action.params}
        try:
            result = await self._dispatch(action, cwd)
            LOG.info("OK %s %s", action.kind, action.params)
            return {**base, "ok": True, "result": result}
        except Exception as exc:  # noqa: BLE001 — todo erro vira resposta + log
            message = exc.message if isinstance(exc, TonyError) else f"{type(exc).__name__}: {exc}"
            hint = hint_for(exc)
            LOG.error("FALHA %s %s: %s", action.kind, action.params, message)
            self._record_error(phrase, action, message, hint, exc)
            return {**base, "ok": False, "error": message[:2000], "hint": hint}

    # Guarda o erro em ~/.tony/logs/errors.jsonl (uma linha JSON por erro). A IA lê com "tony erros".
    def _record_error(self, phrase: str, action: Action, message: str, hint: str, exc: Exception) -> None:
        entry = {
            "time": datetime.now().isoformat(timespec="seconds"), "phrase": phrase, "step": action.source,
            "action": action.kind, "error": message[:2000], "hint": hint,
            "trace": "" if isinstance(exc, TonyError) else "".join(traceback.format_exception(exc))[-3000:],
        }
        try:
            self.settings.logs_dir.mkdir(parents=True, exist_ok=True)
            with open(self.settings.logs_dir / "errors.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as log_exc:
            LOG.warning("Não consegui gravar errors.jsonl: %s", log_exc)

    # O "roteador": olha o tipo da ação (kind) e chama o módulo certo.
    # Ordem importa: primeiro casos especiais, depois navegador, depois ações do sistema.
    async def _dispatch(self, action: Action, cwd: str | None) -> dict[str, Any]:
        kind, p = action.kind, action.params
        b = self.browser
        if kind == "unknown":
            text = p.get("text", "")
            if text.strip().lower() in LONE_VERBS:
                raise TonyError(f"Faltou dizer o quê: '{text}'.",
                                f"Complete a frase, ex.: tony \"{text.strip()} o youtube\".")
            raise TonyError(f"Não entendi: '{text}'.",
                            "Reformule começando com um verbo. Exemplos: " + " | ".join(HELP_EXAMPLES[:10]))
        if kind == "help":
            return {"examples": HELP_EXAMPLES}
        # Sem navegador aberto, "lê a tela" vira um print + OCR da tela do computador.
        if kind in DESKTOP_READERS and not b.is_open:
            return await asyncio.to_thread(self._desktop_ocr)
        if kind == "click_text" and not b.is_open:  # sem site aberto: clica no texto da tela do PC
            return await asyncio.to_thread(screen.click_text, p["text"])
        if kind in NEEDS_PAGE and not b.is_open:
            raise TonyError("Nenhuma página aberta no navegador.", "Abra um site antes: tony \"abre o google\".")
        # Ações do navegador (Playwright). Todas são assíncronas: por isso o "await" ao chamar.
        browser_actions = {
            "navigate": lambda: b.navigate(p["url"]),
            "search": lambda: b.search(p["query"], p.get("site", "google")),
            "youtube_play": lambda: b.youtube_play(p["query"]),
            "click_text": lambda: b.click_text(p["text"], p.get("role")),
            "click_selector": lambda: b.click_selector(p["selector"]),
            "click_nth": lambda: b.click_nth(p["n"], p.get("what", "resultado")),
            "scroll": lambda: b.scroll(p.get("direction", "down"), p.get("times", 1)),
            "back": b.back, "forward": b.forward, "reload": b.reload, "close_tab": b.close_tab,
            "new_tab": lambda: b.new_tab(p.get("url")), "page_info": b.page_info, "close_browser": b.close,
            "extract": lambda: b.extract(p["selector"]), "ocr": b.ocr,
            "download": lambda: web_extra.download(b, p["target"], p.get("folder"), cwd),
            "save_page": lambda: web_extra.save_page(b, p.get("format", "pdf"), p.get("name"), cwd),
            "select_option": lambda: web_extra.select_option(b, p["option"], p.get("field")),
            "upload": lambda: web_extra.upload(b, p["path"], cwd),
            "hover": lambda: web_extra.hover(b, p["text"]),
            "list_tabs": lambda: web_extra.list_tabs(b), "switch_tab": lambda: web_extra.switch_tab(b, p["n"]),
        }
        if kind in browser_actions:
            return await browser_actions[kind]()
        if kind in PAGE_READERS:
            return await b.read(kind)
        # Digitar/apertar teclas: no navegador se houver site aberto, senão no desktop (teclado virtual).
        if kind == "type_text":
            if p.get("desktop") or not b.is_open:
                return await asyncio.to_thread(desktop.type_text, p["text"])
            return await b.type_text(p["text"], p.get("field"))
        if kind == "press_keys":
            if p.get("desktop") or not b.is_open:
                return await asyncio.to_thread(desktop.press_keys, p["keys"])
            return await b.press_keys(p["keys"])
        if kind == "screenshot":
            if p.get("desktop") or not b.is_open:
                return await asyncio.to_thread(desktop.screenshot, self.settings.screenshots_dir)
            return {"screenshot": await b.screenshot()}
        if kind == "wait":
            await asyncio.sleep(float(p.get("seconds", 2)))
            return {"waited_seconds": p.get("seconds", 2)}
        if kind == "net_portal_login":
            return await self._portal_login(p.get("site"))
        if kind == "net_boost":
            return await self._boost_with_site_test(p.get("medium"))
        if kind == "site_speed":
            result = await self._site_speed()
            if result is None:
                raise TonyError("Não consegui medir no fast.com.", 'Tente: tony "testa a velocidade da internet".')
            return result
        # Equipe de agentes (agents.py): roda numa thread; o par "controlar" executa os passos
        # chamando _run_action aqui no loop (run_coroutine_threadsafe = pedir ao loop e esperar).
        if kind == "agents":
            from tony import agents

            loop = asyncio.get_running_loop()

            def runner(step_action: Action) -> dict[str, Any]:
                coro = self._run_action(step_action, cwd, p["request"])
                return asyncio.run_coroutine_threadsafe(coro, loop).result()

            return await asyncio.to_thread(agents.run_sync, p["request"], cwd, runner)
        if kind in ("agents_status", "agents_toggle"):
            from tony import agents

            return agents.status() if kind == "agents_status" else agents.toggle(p["on"], p.get("team"))
        # Importado aqui dentro (import "preguiçoso") para não carregar o atualizador sem necessidade.
        if kind == "update":
            from tony.updater import update

            return await asyncio.to_thread(update)
        # Todo o resto é código normal (bloqueante): roda numa thread para não travar o loop async.
        return await asyncio.to_thread(self._system_action, kind, p, cwd)

    @staticmethod
    # Tabela de ações do sistema: programas, arquivos, mouse, volume, jogos, Minecraft, rede...
    # Para ensinar uma ação nova ao Tony: crie a função no módulo e adicione uma linha aqui
    # (e a frase correspondente no parser.py).
    def _system_action(kind: str, p: dict[str, Any], cwd: str | None) -> dict[str, Any]:
        handlers = {
            "run_command": lambda: system.run_command(p["command"], cwd),
            "open_app": lambda: system.open_app(p["name"]),
            "open_terminal": system.open_terminal,
            "open_path": lambda: system.open_path(p["path"], cwd),
            "write_file": lambda: system.write_file(p["path"], p.get("content", ""), cwd),
            "make_dir": lambda: system.make_dir(p["path"], cwd),
            "read_file": lambda: system.read_file(p["path"], cwd),
            "list_files": lambda: system.list_files(p.get("path", "."), cwd),
            "mouse_click": lambda: desktop.mouse_click(p["x"], p["y"], p.get("button", "left")),
            "mouse_move": lambda: desktop.mouse_move(p["x"], p["y"]),
            "focus_window": lambda: desktop.focus_window(p["title"]),
            "delete_screenshot": lambda: desktop.delete_screenshots(load_settings().screenshots_dir, p.get("path")),
            "game_shot": lambda: screen.game_shot(),
            "window_shot": lambda: screen.window_shot(p.get("name")),
            # "... na janela do X": foco relâmpago (traz a janela, age, devolve o foco) — window_bg.py.
            "window_click": lambda: window_bg.window_click(p["name"], p["x"], p["y"], p.get("button", "left")),
            "window_keys": lambda: window_bg.window_keys(p["name"], p["keys"]),
            "window_type": lambda: window_bg.window_type(p["name"], p["text"]),
            "clock": everyday.clock, "volume_get": everyday.volume_get,
            "volume_set": lambda: everyday.volume_set(p.get("level"), p.get("delta"), p.get("mute")),
            "close_app": lambda: everyday.close_app(p["name"]),
            "game_act": lambda: games.game_act(p), "game_look": lambda: games.game_look(p),
            "game_launch": lambda: games.game_launch(p["name"]),
            "game_list": lambda: games.game_list(), "game_select": lambda: games.game_select(p),
            "learn": knowledge.learn, "knowledge_summary": knowledge.summary,
            "screen_scan": screen.scan, "screen_click": lambda: screen.click_text(p["text"]),
            "screen_wait": lambda: _screen_wait(p["text"], p.get("seconds", 60)),
            "vision_see": lambda: vision.see(p["thing"]), "vision_describe": vision.describe,
            "mc_harvest": lambda: mc_survival.harvest(p["thing"], p.get("rounds", 5)),
            "app_study": lambda: app_study.study(p["name"]),
            "mc_new_world": lambda: {"opened": mc_play.open_game(), **mc_play.create_world()},
            "mc_find": lambda: mc_play.find_ore(p["ore"]),
            "mc_where": lambda: mc_world.player_position(mc_world.newest_world()),
            # Um comando ("command") ou vários em sequência ("commands"), no chat do Minecraft (+ respostas do jogo).
            "mc_command": lambda: mc_play.chat_many(p.get("commands") or [p["command"]]),
            # Mundo inteiro: varredura (só leitura), backup, obra a partir de um plano JSON e desfazer.
            "mc_scan": lambda: mc_scan.scan_world(mc_world.find_world(p.get("world"))),
            "mc_backup": lambda: mc_play.backup_world(mc_world.find_world(p.get("world"))),
            "mc_build": lambda: mc_build.build(p["plan"], p.get("replace", False), cwd),
            "mc_build_undo": lambda: mc_build.undo(p.get("name")),
            "mc_mission": lambda: mc_play.mission(p.get("ore", "diamante"), p.get("new_world", False), p.get("count", 1)),
            "allow_keyboard": kaspersky.allow_keyboard, "block_keyboard": kaspersky.block_keyboard,
            **_files_and_network(kind, p, cwd),
        }
        if kind not in handlers:
            raise TonyError(f"Ação sem implementação: {kind}", "Isso é um bug do Tony — reporte no GitHub.")
        return handlers[kind]()

    # Tira um print do desktop e extrai o texto com OCR (Tesseract).
    def _desktop_ocr(self) -> dict[str, Any]:
        """'lê a tela' sem navegador aberto: print do computador + OCR."""
        shot = desktop.screenshot(self.settings.screenshots_dir)
        from tony.screen import image_text

        text = image_text(shot["screenshot"])
        return {"source": "desktop", "screenshot": shot["screenshot"], "text": text.strip()[:20000],
                "note": "Nenhum site aberto no navegador do Tony: li a tela do computador."}

    # Mede a velocidade no fast.com usando o navegador do Tony. Devolve None se não conseguir
    # (a medição é só informativa: nunca deve fazer o boost falhar).
    async def _site_speed(self) -> dict[str, Any] | None:
        for attempt in range(2):  # se a janela for fechada no meio, reabre e tenta mais uma vez
            try:
                return await web_extra.site_speed_test(self.browser)
            except Exception as exc:  # noqa: BLE001 — medição é só informativa
                LOG.warning("Teste no fast.com falhou (tentativa %s): %s", attempt + 1, exc)
                if "closed" in str(exc).lower():
                    await self.browser.close()
                    continue
                return None
        return None

    # Boost de rede com prova: mede antes, aplica, mede depois e mostra a diferença.
    async def _boost_with_site_test(self, medium: str | None) -> dict[str, Any]:
        """1 'Sim' -> mede no fast.com -> boost -> mede de novo -> resumo antes/depois."""
        medium = await asyncio.to_thread(netboost.ask_and_confirm, medium)
        before = await self._site_speed()
        result = await asyncio.to_thread(netboost.boost, medium, before is None, True)
        after = await self._site_speed()
        if before and after:
            result.pop("speed_mbps", None)
            result["speed_test_fast_com"] = {"antes": before, "depois": after}
            result["summary"] = _speed_summary(before, after)
        return result

    # Wi-Fi de escola/hotel: acha a página de login, abre para o USUÁRIO digitar a senha
    # (o Tony nunca digita senhas), espera a internet liberar e abre o site pedido.
    async def _portal_login(self, site: str | None) -> dict[str, Any]:
        """Wi-Fi com página de login: abre o login no navegador do Tony, espera liberar e abre o site pedido."""
        url = await asyncio.to_thread(netfix.find_portal, site)
        if not url:
            return {"portal": False, "message": "Esta rede não pede login (nenhuma página de login encontrada).",
                    "next": 'Se nada abre, rode: tony "a internet não funciona nessa rede"'}
        page = await asyncio.to_thread(netfix.login_page_info, url)
        await self.browser.navigate(url)
        if not await asyncio.to_thread(netfix.wait_released, site):
            raise TonyError(f"O login da rede não foi feito em {netfix.LOGIN_WAIT_SECONDS // 60} minutos.",
                            "A página de login continua aberta no navegador do Tony: o usuário entra e repete.")
        result: dict[str, Any] = {"portal": True, "login_page": page, "released": True}
        if site:
            result["opened"] = await self.browser.navigate(f"https://{site}/")
        return result

    # Fecha o navegador ao encerrar o Tony.
    async def shutdown(self) -> None:
        await self.browser.close()
