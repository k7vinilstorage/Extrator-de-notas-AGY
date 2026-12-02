import os
import tempfile

# Antes de importar a API: o token é obrigatório, e o modelo escolhido não pode cair no
# arquivo de verdade (~/extrator-modelo.json) de quem roda os testes.
os.environ.setdefault("EXTRATOR_API_TOKEN", "segredo-de-teste")
os.environ["EXTRATOR_MODELO_ARQUIVO"] = os.path.join(tempfile.mkdtemp(prefix="extrator-teste-"), "modelo.json")
