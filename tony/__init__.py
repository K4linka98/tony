"""Tony — agente de automação local que qualquer IA pode usar por frases.

Uso: tony "abre o youtube e toca lofi"
"""

# COMO LER ESTE ARQUIVO (para aprender):
#   Uma pasta com um arquivo "__init__.py" vira um PACOTE Python: é isso que permite
#   escrever "from tony import parser" em qualquer lugar. O Python roda este arquivo
#   UMA vez, na primeira vez que alguém faz "import tony".
#   Aqui ele é de propósito pequeno: só a descrição acima (a "docstring" do pacote,
#   que aparece em help(tony)) e o número da versão. Coisa pesada aqui deixaria
#   TODO import do Tony mais lento.

# Versão do Tony, no formato "MAIOR.MENOR.CORREÇÃO" (versionamento semântico).
# Quem usa: o pyproject.toml lê daqui a versão do pacote instalado
# (version = { attr = "tony.__version__" }) e o servidor HTTP (server.py) a
# devolve para a IA. Os dois sublinhados antes e depois do nome são a convenção
# do Python para "informação especial do módulo".
__version__ = "2.0.0"
