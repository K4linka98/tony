"""Permite rodar `python -m tony`."""

# COMO LER ESTE ARQUIVO (para aprender):
#   Quando você roda "python -m tony ...", o Python procura dentro do pacote tony um
#   arquivo chamado "__main__.py" e o executa. É a "porta de entrada" do pacote.
#   O comando "tony" do terminal faz a mesma coisa por outro caminho (o pyproject.toml
#   aponta direto para tony.cli:main). Aqui só passamos a bola para a função main().

import sys  # sys.exit(codigo) encerra o programa devolvendo um código ao terminal.

from tony.cli import main  # main() = a linha de comando do Tony (entende os argumentos e age).

# Este "if" só é verdadeiro quando o arquivo é EXECUTADO (python -m tony), e não quando
# é apenas importado por outro módulo. __name__ vale "__main__" no arquivo que está rodando.
if __name__ == "__main__":
    # main() devolve um número: 0 = deu certo, outro = deu erro. sys.exit repassa esse
    # número ao terminal (em scripts, "echo $?" mostra ele).
    sys.exit(main())
