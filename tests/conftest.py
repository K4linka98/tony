"""Os testes nunca escrevem no ~/.tony de verdade (logs, token, tarefas, conhecimento)."""

import os
import tempfile

os.environ["TONY_HOME"] = tempfile.mkdtemp(prefix="tony-tests-")
os.environ["TONY_AUTO_UPDATE"] = "0"
