"""Erro padrão do Tony: sempre traz uma dica de como corrigir.

A IA lê `hint` e consegue se corrigir sozinha (reformular a frase,
rodar `tony doctor --fix`, instalar algo).
"""

from __future__ import annotations


# Uma classe de erro própria: herda de Exception ("é um tipo de" Exception) e ganha o campo hint.
# Use assim: raise TonyError("o que deu errado", "como corrigir").
class TonyError(Exception):
    def __init__(self, message: str, hint: str = "") -> None:
        # super() chama o __init__ da classe-mãe (Exception), para o erro funcionar como qualquer outro.
        super().__init__(message)
        self.message = message
        self.hint = hint

    # Converte o erro num dicionário pronto para virar JSON.
    def to_dict(self) -> dict[str, str]:
        data = {"error": self.message}
        if self.hint:
            data["hint"] = self.hint
        return data


_DNS_HINT = ('Sem DNS nesta rede: rode tony "a internet não funciona nessa rede" (diagnóstico) e, se ele indicar, '
             'tony "conserta a internet".')

# Erros conhecidos -> dica de correção. Aplicado a QUALQUER exceção.
KNOWN_FIXES: tuple[tuple[str, str], ...] = (
    ("Executable doesn't exist", "Navegador do Playwright ausente: rode `tony doctor --fix`."),
    ("playwright install", "Rode `tony doctor --fix` para instalar o navegador."),
    ("No module named 'playwright'", "Dependência ausente: rode `tony doctor --fix`."),
    ("No module named", "Dependência ausente: rode `tony doctor --fix`."),
    ("Host system is missing dependencies", "Faltam bibliotecas do sistema para o Chromium: rode `tony doctor` e siga a instrução."),
    ("Temporary failure in name resolution", _DNS_HINT),
    ("EAI_AGAIN", _DNS_HINT),
    ("getaddrinfo failed", _DNS_HINT),
    ("net::ERR_NAME_NOT_RESOLVED", "Endereço não encontrado: confira a URL. Se NENHUM site abre, rode "
                                   'tony "a internet não funciona nessa rede".'),
    ("Timeout", "A página demorou ou o elemento não existe. Rode `tony \"lê a tela\"` para ver o que há na página."),
    ("net::ERR_INTERNET_DISCONNECTED", "Sem internet."),
    ("Target page, context or browser has been closed", "O navegador foi fechado; repita o comando que ele reabre."),
    ("DISPLAY", "Sem interface gráfica (DISPLAY). Use TONY_HEADLESS=1 para o navegador ou rode numa sessão com tela."),
)


# Escolhe a dica para QUALQUER erro: a do TonyError, senão a primeira de KNOWN_FIXES cujo trecho
# aparece na mensagem, senão uma dica genérica.
def hint_for(exc: BaseException) -> str:
    if isinstance(exc, TonyError) and exc.hint:
        return exc.hint
    text = str(exc)
    for needle, hint in KNOWN_FIXES:
        if needle in text:
            return hint
    return "Veja `tony erros` e o log completo em ~/.tony/logs/tony.log."
