"""Linha de comando do Tony.

  tony "abre o youtube e toca lofi"     executa uma frase (padrão)
  tony --fundo "frase"                  executa em segundo plano (volta na hora; avisa ao terminar)
  tony --agora "frase"                  espera o resultado, mesmo com o modo fundo ligado
  tony ligar-fundo | desligar-fundo     Tony sempre ligado com o PC + segundo plano como padrão
  tony tarefas | tarefa <id>            tarefas em segundo plano / resultado de uma delas
  tony aprender                         lê os programas e jogos instalados e guarda o que aprendeu
  tony liberar-teclado                  desliga a proteção BadUSB do Kaspersky (pede a senha) p/ o Tony mexer em jogos
  tony bloquear-teclado                 religa a proteção BadUSB do Kaspersky
  tony ajuda                            exemplos de frases
  tony doctor [--fix]                   diagnóstico / correção automática
  tony erros [N]                        últimos erros com dica de correção
  tony log [N]                          últimas linhas do log
  tony atualizar [--checar]             atualiza pelo GitHub
  tony status | parar                   servidor em segundo plano
  tony servidor [--porta 8765]          API HTTP local (127.0.0.1 + token)
  tony mcp                              servidor MCP (stdio)
  tony instalar-skill | desinstalar     skill nas IAs
  tony instalar-mcp                     registra o tony-mcp (visão e ação) nas IAs
  tony ativar-admin | desativar-admin   ações de administrador com "Sim" em vez de senha (Linux)
  tony ativado | reverter-tudo          o que o Tony mudou no PC / desfazer tudo
  tony ativar-boost-rede [wifi|cabo]    boost só da rede (pergunta Cabo/Wi-Fi e confirma) · reverter-boost-rede
  tony versao

COMO LER ESTE ARQUIVO (para aprender):
Quando você digita `tony "..."` no terminal, é a função `main` (lá no fim) que roda primeiro.
Ela olha as palavras que você passou (os "argumentos"), decide se é um COMANDO fixo (ajuda, doctor...)
ou uma FRASE para executar, e chama a função certa. Este arquivo NÃO sabe apertar teclas nem abrir
programas — ele só ENTENDE a linha de comando e repassa o trabalho para o "engine" (motor) ou para
o "client" (que fala com o servidor de segundo plano). É a recepção do Tony.
"""

from __future__ import annotations

import argparse  # ferramenta padrão do Python para ler opções de linha de comando (ex.: --porta 8765).
import asyncio  # roda código "assíncrono" (que espera coisas sem travar); o engine é assíncrono.
import io  # usado para ajustar a codificação de texto do terminal (acentos).
import os  # os.getcwd() = pasta atual; usado para o Tony saber de onde foi chamado.
import re
import sys  # sys.argv = a lista de palavras que você digitou; sys.stdout/stderr = saídas do terminal.

from tony import __version__, client  # __version__ = número da versão; client = fala com o servidor de fundo.
from tony.cli_support import emit, recent_errors, tail_log  # emit = imprime a resposta (em JSON); os outros leem erros/log.
from tony.config import DAEMON_IDLE_SECONDS, load_settings  # configurações do Tony.
from tony.errors import TonyError

# "Apelidos": várias formas de escrever o mesmo comando viram uma só (à esquerda o que você digita,
# à direita o nome oficial). Assim "help", "--help" e "-h" todos viram "ajuda". É um dicionário.
ALIASES = {
    "help": "ajuda", "--help": "ajuda", "-h": "ajuda",
    "version": "versao", "--version": "versao", "versão": "versao",
    "update": "atualizar", "errors": "erros", "logs": "log",
    "stop": "parar", "serve": "servidor", "server": "servidor",
    "install-skill": "instalar-skill", "uninstall": "desinstalar", "install-mcp": "instalar-mcp",
    "enable-admin": "ativar-admin", "disable-admin": "desativar-admin",
    "ativar-boost-rede": "boost-rede", "boost": "boost-rede", "reverter-boost-rede": "reverter-boost-rede",
    "activated": "ativado", "ativados": "ativado", "revert-all": "reverter-tudo",
    "jobs": "tarefas", "job": "tarefa", "fundo": "ligar-fundo", "background": "ligar-fundo",
    "ligar-segundo-plano": "ligar-fundo", "learn": "aprender", "aprende": "aprender",
    "liberar-teclado": "liberar-teclado", "allow-keyboard": "liberar-teclado",
    "bloquear-teclado": "bloquear-teclado", "block-keyboard": "bloquear-teclado", "desligar-segundo-plano": "desligar-fundo",
}
# Conjunto (set, com chaves {}) de todos os COMANDOS fixos. Se a primeira palavra está aqui, é um
# comando (e não uma frase). Um `set` é usado porque checar "x in COMMANDS" é muito rápido.
COMMANDS = {"ajuda", "versao", "doctor", "erros", "log", "atualizar", "status", "parar", "servidor",
            "mcp", "instalar-skill", "instalar-mcp", "desinstalar", "ativar-admin", "desativar-admin", "admin-status",
            "ativado", "reverter-tudo", "boost-rede", "reverter-boost-rede", "tarefas", "tarefa",
            "ligar-fundo", "desligar-fundo", "aprender", "liberar-teclado", "bloquear-teclado"}
BACKGROUND_FLAGS = ("--fundo", "--background", "--bg")  # formas de pedir "execute em segundo plano".
FOREGROUND_FLAGS = ("--agora", "--esperar", "--wait")  # formas de pedir "espere o resultado aqui".
# Regex que acha as palavras "em segundo plano" no começo OU no fim da frase, para removê-las.
# re.IGNORECASE = não liga para maiúsculas/minúsculas. `|` separa os dois casos (começo | fim).
_BACKGROUND_WORDS = re.compile(r"^\s*em\s+(?:segundo\s+plano|background)\s*[,:]?\s*"
                               r"|[,\s]+em\s+(?:segundo\s+plano|background)\s*[.!]?\s*$", re.IGNORECASE)


def _utf8_console() -> None:
    """Garante que o terminal escreva em UTF-8 (senão acentos e emojis podem sair errados no Windows)."""
    for stream_name in ("stdout", "stderr"):  # as duas saídas: normal e de erros.
        stream = getattr(sys, stream_name)  # getattr(sys, "stdout") é o mesmo que sys.stdout.
        # Se a saída é de texto e NÃO está em utf-8, reconfigura para utf-8 (trocando o que não couber).
        if isinstance(stream, io.TextIOWrapper) and (stream.encoding or "").lower() != "utf-8":
            stream.reconfigure(encoding="utf-8", errors="replace")


def _wants_background(phrase: str, mode: str | None) -> tuple[str, bool]:
    """Decide se a frase vai para a fila. Leituras sempre respondem na hora (a IA precisa do resultado).

    Devolve uma TUPLA (frase_limpa, vai_para_o_fundo?). Ex.: ("abre o youtube", True).
    """
    from tony.jobs import needs_answer  # import local: evita carregar esses módulos quando não precisa.
    from tony.service import background_default

    stripped = _BACKGROUND_WORDS.sub("", phrase).strip()  # tira as palavras "em segundo plano" da frase.
    asked = stripped != phrase.strip()  # se a frase mudou, é porque o usuário PEDIU segundo plano.
    if mode == "agora":  # --agora força esperar o resultado aqui.
        return stripped, False
    # Vai para o fundo se: pediu com --fundo, OU escreveu "em segundo plano", OU o modo fundo é o padrão.
    wanted = mode == "fundo" or asked or background_default(load_settings())
    # MAS: se a frase precisa de resposta (ex.: "lê a tela"), nunca vai para o fundo (a IA espera o resultado).
    return stripped, wanted and not needs_answer(stripped)


def _submit_background(phrase: str) -> int | None:
    """Manda a frase para a FILA do servidor de segundo plano e avisa o usuário. None = sem servidor."""
    settings = load_settings()
    try:
        answer = client.submit(settings, phrase, os.getcwd())  # envia ao servidor; os.getcwd() = pasta atual.
    except client.DaemonUnavailable:
        return None  # sem servidor: executa direto
    job = answer.get("job") or {}  # dados da tarefa criada (id, posição na fila).
    # emit imprime a resposta em JSON para quem chamou (a IA) ler.
    emit({"ok": bool(answer.get("ok")), "background": True, "phrase": phrase, "job": job.get("id"),
          "position": job.get("position"),
          "message": "Executando em segundo plano. Aparece uma notificação ao terminar.",
          "check": f"tony tarefa {job.get('id')}"})
    return 0 if answer.get("ok") else 1  # 0 = sucesso, 1 = falha (convenção dos programas de terminal).


def _run_phrase(phrase: str, direct: bool, mode: str | None = None) -> int:
    """Executa uma frase. Tenta pelo servidor; se não houver, roda direto aqui. Devolve o código de saída."""
    settings = load_settings()
    if not direct:  # modo normal (não --direto): tenta usar o servidor de segundo plano.
        phrase, background = _wants_background(phrase, mode)
        if background:  # deve ir para a fila?
            code = _submit_background(phrase)
            if code is not None:  # conseguiu enfileirar -> terminou aqui.
                return code
        try:
            result = client.run(settings, phrase, os.getcwd())  # pede ao servidor para executar e esperar.
            emit(result)
            return 0 if result.get("ok") else 1
        except client.DaemonUnavailable as exc:  # sem servidor: avisa e cai para a execução direta.
            warning = f"Servidor em segundo plano indisponível ({exc}); executando direto."
    else:
        warning = None
    from tony.engine import Engine  # o "motor" que realmente executa as frases.

    # `async def` cria uma função assíncrona. O engine é assíncrono porque o navegador dele espera páginas.
    async def once():
        engine = Engine(settings)
        try:
            return await engine.run(phrase, os.getcwd())  # `await` = "espera terminar" sem travar o programa.
        finally:
            await engine.shutdown()  # fecha o navegador etc. no fim, sempre.

    result = asyncio.run(once())  # asyncio.run inicia o "loop" assíncrono e roda a função once() até o fim.
    if warning:
        result["warning"] = warning + " O navegador fecha ao terminar."
    emit(result)
    return 0 if result.get("ok") else 1


def _cmd_server(argv: list[str]) -> int:
    """Comando `tony servidor`: liga a API HTTP local. Usa argparse para ler --porta, --host etc."""
    parser = argparse.ArgumentParser(prog="tony servidor")
    parser.add_argument("--porta", "--port", type=int, default=8765)  # porta de rede; padrão 8765.
    parser.add_argument("--host", default="127.0.0.1")  # 127.0.0.1 = só este PC (seguro).
    parser.add_argument("--daemon", action="store_true", help=argparse.SUPPRESS)  # modo serviço (oculto do help).
    parser.add_argument("--persistente", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)  # lê os argumentos de acordo com as regras acima.
    from tony.server import TonyServer

    settings = load_settings()
    if args.host not in ("127.0.0.1", "localhost", "::1"):  # host diferente = exposto na rede: avisa do risco.
        print("AVISO: servidor exposto na rede. Qualquer um com o token controla este PC.", file=sys.stderr)
    if args.daemon:  # --persistente: serviço do sistema, nunca fecha por falta de uso
        server = TonyServer(settings, port=0, idle_seconds=None if args.persistente else DAEMON_IDLE_SECONDS)
    else:
        server = TonyServer(settings, host=args.host, port=args.porta, idle_seconds=None)
        # Mostra a URL e um exemplo de uso. file=sys.stderr manda para a saída de erros (não polui a de dados).
        print(f"Tony HTTP em http://{args.host}:{server.port}  (token em {settings.token_file})", file=sys.stderr)
        print('Ex.: curl -H "Authorization: Bearer $(cat ~/.tony/token)" '
              f'-d \'{{"phrase":"abre o google"}}\' http://{args.host}:{server.port}/run', file=sys.stderr)
    server.serve_forever()  # fica rodando, atendendo pedidos, até ser parado.
    return 0


def _cmd_update(argv: list[str]) -> int:
    """Comando `tony atualizar`: baixa a versão nova pelo GitHub (ou só checa com --checar)."""
    from tony.updater import check, update

    quiet = "--silencioso" in argv or "--quiet" in argv  # modo silencioso: não imprime nada.
    try:
        result = check() if ("--checar" in argv or "--check" in argv) else update()
    except TonyError as exc:
        if quiet:
            return 1
        emit({"ok": False, **exc.to_dict()})  # imprime o erro de forma amigável.
        return 1
    if not quiet:
        emit({"ok": True, **result})
    return 0


def _cmd_simple(command: str, argv: list[str]) -> int:
    """Executa os comandos fixos "simples" (ajuda, versao, doctor, erros, log, tarefas...).

    É uma cadeia de if/elif: cada ramo cuida de um comando. Os imports ficam dentro de cada ramo
    para o Tony iniciar rápido (só carrega o módulo do comando que você realmente usou).
    """
    settings = load_settings()
    number = int(argv[0]) if argv and argv[0].isdigit() else None  # alguns comandos aceitam um número (ex.: erros 10).
    if command == "ajuda":
        from tony.engine import HELP_EXAMPLES

        print(__doc__.strip(), file=sys.stdout)  # __doc__ é o texto lá do topo deste arquivo (a ajuda).
        emit({"exemplos_de_frases": HELP_EXAMPLES})
    elif command == "versao":
        emit({"version": __version__})
    elif command == "doctor":
        from tony import doctor

        report = doctor.fix() if ("--fix" in argv or "--corrigir" in argv) else doctor.diagnose()
        emit(report)
        return 0 if report["ok"] else 1
    elif command == "erros":
        emit(recent_errors(settings, number or 5))  # `number or 5`: usa o número dado, ou 5 se não veio.
    elif command == "log":
        print("\n".join(tail_log(settings, number or 40)))  # junta as últimas linhas do log com quebra de linha.
    elif command == "status":
        from tony import service

        emit({**(client.status(settings) or {"running": False}), **service.info(settings)})  # junta dois dicionários.
    elif command in ("tarefas", "tarefa"):
        job_id = argv[0] if command == "tarefa" and argv else None  # "tarefa <id>" pede uma tarefa específica.
        try:
            emit(client.jobs(settings, job_id))
        except client.DaemonUnavailable:
            emit({"ok": False, "error": "O servidor em segundo plano não está rodando.",
                  "hint": "Ligue com `tony ligar-fundo` (as tarefas antigas ficam em ~/.tony/jobs.json)."})
            return 1
    elif command == "aprender":
        from tony import knowledge

        emit(knowledge.learn())  # lê os programas/jogos instalados e guarda.
    elif command in ("liberar-teclado", "bloquear-teclado"):
        from tony import kaspersky

        emit(kaspersky.allow_keyboard() if command == "liberar-teclado" else kaspersky.block_keyboard())
    elif command in ("ligar-fundo", "desligar-fundo"):
        from tony import service

        # Escolhe a função (enable/disable) e já a chama com (settings, client.stop).
        emit((service.enable if command == "ligar-fundo" else service.disable)(settings, client.stop))
    elif command == "parar":
        emit({"stopped": client.stop(settings)})
    elif command == "mcp":
        from tony.mcp_server import main as mcp_main

        mcp_main()  # inicia o servidor MCP (como as IAs conversam com o Tony).
    elif command == "instalar-skill":
        from tony.skills import install_skills

        emit({"installed": install_skills()})
    elif command == "instalar-mcp":
        from tony.mcp_register import register

        result = register()
        emit(result)
        return 0 if result["ok"] else 1
    elif command in ("boost-rede", "reverter-boost-rede"):
        medium = argv[0] if argv and argv[0] in ("wifi", "cabo", "ambos") else ""  # cabo/wifi/ambos.
        if command == "boost-rede":  # passa pelo motor: 1 'Sim', fast.com antes/depois e resumo
            phrase = f"ativa o boost de rede {'no ' + medium if medium in ('wifi', 'cabo') else ''}".strip()
            return _run_phrase(phrase + (" cabo e wifi" if medium == "ambos" else ""), direct=False)
        from tony import netboost

        emit(netboost.revert())
    elif command in ("ativado", "reverter-tudo"):
        from tony import activated

        emit(activated.list_activated() if command == "ativado" else activated.revert_all())
    elif command in ("ativar-admin", "desativar-admin", "admin-status"):
        from tony import admin

        # Um dicionário que mapeia o comando para a função, e `[command]()` já chama a escolhida.
        emit({"ativar-admin": admin.enable, "desativar-admin": admin.disable,
              "admin-status": admin.status}[command]())
    elif command == "desinstalar":
        from tony import service
        from tony.skills import uninstall_skills

        service.disable(settings, client.stop)  # desliga o serviço de fundo antes de remover.
        emit({"removed_skills": uninstall_skills(),
              "note": f"Para remover tudo apague a pasta {settings.home} e o comando `tony` do PATH."})
    return 0


def main(argv: list[str] | None = None) -> int:
    """FUNÇÃO PRINCIPAL: é por aqui que tudo começa quando você roda `tony ...`.

    `argv` são as palavras digitadas (sem o "tony"). Se None, usa as de verdade (sys.argv).
    Devolve o "código de saída": 0 = sucesso, outro número = algum problema.
    """
    _utf8_console()  # arruma o terminal para UTF-8.
    args = list(sys.argv[1:] if argv is None else argv)  # pega os argumentos (pula o nome do programa).
    direct, mode = False, None  # direct = executar sem servidor; mode = "fundo"/"agora"/None.
    # Primeiro consome as "flags" do começo (--direto, --fundo, --agora...), uma por uma.
    while args and args[0] in ("--direto", "--direct", *BACKGROUND_FLAGS, *FOREGROUND_FLAGS):
        flag, args = args[0], args[1:]  # tira a primeira palavra e guarda em `flag`.
        if flag in BACKGROUND_FLAGS:
            mode = "fundo"
        elif flag in FOREGROUND_FLAGS:
            mode = "agora"
        else:
            direct = True
    if not args:  # não sobrou nada para fazer: mostra uma dica.
        emit({"ok": False, "error": "Diga o que fazer.", "hint": 'Ex.: tony "abre o youtube"  |  tony ajuda'})
        return 2
    command = ALIASES.get(args[0], args[0])  # traduz apelido -> nome oficial (ou mantém a palavra).
    if command not in ("atualizar", "mcp", "servidor"):  # nesses três não checamos atualização (poderia atrapalhar).
        from tony.updater import maybe_auto_update

        maybe_auto_update(load_settings())  # em segundo plano, no máximo 1x/dia
    try:
        # Decide o que é: servidor, atualizar, um comando fixo, ou (senão) uma frase para executar.
        if command == "servidor":
            return _cmd_server(args[1:])
        if command == "atualizar":
            return _cmd_update(args[1:])
        if command in COMMANDS and len(args) <= 3:  # comando fixo (com no máximo 2 argumentos).
            return _cmd_simple(command, args[1:])
        return _run_phrase(" ".join(args), direct, mode)  # junta tudo numa frase e executa.
    except KeyboardInterrupt:  # o usuário apertou Ctrl+C.
        return 130  # 130 é o código convencional para "interrompido pelo Ctrl+C".
    except TonyError as exc:  # erro amigável do Tony: imprime bonito em vez de um "tracebak" feio.
        emit({"ok": False, **exc.to_dict()})
        return 1
