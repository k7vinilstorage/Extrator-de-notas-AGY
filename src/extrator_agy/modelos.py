"""Qual modelo do agy o serviço usa, e a troca quando ele some.

O painel escolhe o modelo (`PUT /modelo`) da lista que o próprio agy dá (`GET /modelos`), e
a escolha fica num arquivo do volume: vale na hora e sobrevive a recriar o contêiner.
Prioridade: o arquivo gravado > a variável de ambiente > o padrão do código.

Quando uma atualização do agy tira o modelo escolhido (aconteceu com o "Gemini 3.8 Flash
(Low)"), toda leitura falhava com "invalid model selection". Agora o serviço troca sozinho
pelo mais parecido, grava a troca e refaz a chamada; o painel mostra a troca até alguém
escolher de novo.
"""

import json
import os
import re
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

# Começo da mensagem do agy quando o modelo pedido não existe (a lista vem logo depois).
ERRO_DE_MODELO = "invalid model selection"
VALIDADE_LISTA_S = 600

_NIVEL = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")


class ErroModelos(RuntimeError):
    pass


def ler_lista(texto: str) -> list[str]:
    """Os rótulos de `agy models` ("id<TAB>rótulo") ou da lista do erro ("  rótulo")."""
    if "Available models:" in texto:
        texto = texto.split("Available models:", 1)[1]
    rotulos: list[str] = []
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha or linha.endswith(":") or linha.lower().startswith(("fetching", "error")):
            continue
        rotulo = linha.split("\t")[-1].strip()
        if rotulo and rotulo not in rotulos:
            rotulos.append(rotulo)
    return rotulos


def _partes(rotulo: str) -> tuple[str, str]:
    """("Gemini 4 Neon", "low") de "Gemini 4 Neon (Low)"."""
    m = _NIVEL.match(rotulo)
    return (m.group(1).strip().lower(), m.group(2).strip().lower()) if m else (rotulo.strip().lower(), "")


def substituto(ruim: str, disponiveis: list[str]) -> str | None:
    """O modelo que fica no lugar de `ruim`: só Gemini (cota e custo de outro modelo são outros).

    Ordem: o primeiro Gemini do MESMO nível ("Low" continua "Low"), depois o mesmo nome noutro
    nível, depois o primeiro Gemini da lista.
    """
    geminis = [r for r in disponiveis if r.lower().startswith("gemini") and r != ruim]
    if not geminis:
        return None
    base, nivel = _partes(ruim)
    for grupo in (
        [r for r in geminis if _partes(r)[1] == nivel],
        [r for r in geminis if _partes(r)[0] == base],
        geminis,
    ):
        if grupo:
            return grupo[0]
    return None


def listar_do_agy(timeout_s: int = 60) -> list[str]:
    try:
        saida = subprocess.run(["agy", "models"], capture_output=True, text=True, timeout=timeout_s,
                               stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ErroModelos(f"não foi possível listar os modelos do agy: {e}") from None
    lista = ler_lista(saida.stdout)
    if saida.returncode != 0 or not lista:
        detalhe = (saida.stderr or saida.stdout).strip()[-300:]
        raise ErroModelos(f"agy models falhou (código {saida.returncode}): {detalhe or 'sem lista'}")
    return lista


def _agora() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Modelos:
    def __init__(self, arquivo: Path | str, padrao: str, listar=listar_do_agy):
        self.arquivo = Path(arquivo)
        self.padrao = padrao
        self._listar = listar
        self._trava = threading.Lock()
        self._lista: list[str] | None = None
        self._lista_em = 0.0

    def _ler(self) -> dict:
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return dados if isinstance(dados, dict) else {}

    def _gravar(self, dados: dict) -> None:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.arquivo.parent, prefix=".modelo-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False)
        os.replace(tmp, self.arquivo)

    def atual(self) -> str:
        atual = self._ler().get("atual")
        return atual if isinstance(atual, str) and atual.strip() else self.padrao

    def trocado(self) -> dict | None:
        trocado = self._ler().get("trocado")
        return trocado if isinstance(trocado, dict) else None

    def disponiveis(self, forcar: bool = False) -> list[str]:
        if forcar or self._lista is None or time.monotonic() - self._lista_em > VALIDADE_LISTA_S:
            self._lista = self._listar()
            self._lista_em = time.monotonic()
        return list(self._lista)

    def estado(self) -> dict:
        return {"atual": self.atual(), "padrao": self.padrao, "disponiveis": self.disponiveis(),
                "trocado": self.trocado()}

    def escolher(self, modelo: str) -> str:
        """Grava a escolha; só vale modelo que o agy lista agora. Apaga o aviso de troca."""
        modelo = (modelo or "").strip()
        if modelo not in self.disponiveis(forcar=True):
            raise ValueError(f"o agy não tem o modelo {modelo!r}")
        with self._trava:
            self._gravar({"atual": modelo, "escolhido_em": _agora()})
        return modelo

    def trocar_por_falta(self, ruim: str, lista: list[str] | None = None) -> str | None:
        """O agy recusou `ruim`: grava o substituto e o devolve (None: não há Gemini para pôr).

        Várias leituras em paralelo esbarram no mesmo modelo sumido: a primeira troca, e as
        outras encontram a troca feita e só usam o modelo novo.
        """
        with self._trava:
            atual = self.atual()
            if atual != ruim:
                return atual
            if not lista:
                try:
                    lista = self.disponiveis(forcar=True)
                except ErroModelos:
                    return None
            novo = substituto(ruim, lista)
            if novo is None:
                return None
            self._gravar({"atual": novo, "trocado": {"de": ruim, "para": novo, "em": _agora()}})
            self._lista, self._lista_em = list(lista), time.monotonic()
            return novo
