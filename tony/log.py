"""Log em arquivo + stderr. Nunca escreve no stdout (o stdout é do resultado/MCP)."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from tony.config import load_settings

# Variável "global" do módulo: lembra se o logger já foi montado (montar 2 vezes duplicaria cada linha do log).
_CONFIGURED = False


# Devolve o logger do Tony. Todo módulo chama get_logger("nome") uma vez, no topo.
def get_logger(name: str = "tony") -> logging.Logger:
    # "global" permite ALTERAR a variável do módulo de dentro da função (sem isso, viraria uma variável local nova).
    global _CONFIGURED
    logger = logging.getLogger("tony")
    if not _CONFIGURED:
        _CONFIGURED = True
        logger.setLevel(logging.INFO)
        fmt = logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
        try:
            logs = load_settings().logs_dir
            logs.mkdir(parents=True, exist_ok=True)
            # RotatingFileHandler: quando o tony.log passa de 2 MB, vira tony.log.1 e começa outro (guarda 3 antigos).
            # Assim o log nunca enche o disco.
            file_handler = RotatingFileHandler(
                logs / "tony.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
            )
            file_handler.setFormatter(fmt)
            logger.addHandler(file_handler)
        except OSError:
            pass  # sem permissão de escrita: segue só com stderr
        # No terminal (stderr) só aparecem avisos e erros; o detalhe completo fica no arquivo.
        stderr_handler = logging.StreamHandler(sys.stderr)
        stderr_handler.setLevel(logging.WARNING)
        stderr_handler.setFormatter(fmt)
        logger.addHandler(stderr_handler)
        # Não repassar as mensagens para o logger "raiz" do Python (evita linhas repetidas).
        logger.propagate = False
    # getChild cria "tony.engine", "tony.screen"...: no log dá para ver de qual módulo veio cada linha.
    return logger if name == "tony" else logger.getChild(name)
