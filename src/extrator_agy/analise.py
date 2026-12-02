"""Análises gerenciais com o agy (Balanceamento de atividades e Rotinas automáticas do Domínio)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .agy import MODELO_PADRAO, ErroAgy, rodar_agy

TIPOS = {"balanceamento", "balanceamento_pergunta", "rotinas"}
MAX_CONTEXTO_BYTES = 200_000
MAX_PERGUNTA = 600
MAX_HISTORICO = 6

SCHEMA_BALANCEAMENTO = {
    "type": "object",
    "required": ["resumo_executivo", "destaques", "plano_acao", "riscos"],
    "properties": {
        "resumo_executivo": {"type": "string"},
        "destaques": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["colaborador", "leitura", "acao"],
                "properties": {
                    "colaborador": {"type": "string"},
                    "leitura": {"type": "string"},
                    "acao": {"type": "string"},
                },
            },
        },
        "plano_acao": {"type": "array", "items": {"type": "string"}},
        "riscos": {"type": "array", "items": {"type": "string"}},
    },
}

SCHEMA_PERGUNTA = {
    "type": "object",
    "required": ["resposta"],
    "properties": {
        "resposta": {"type": "string"},
    },
}

SCHEMA_ROTINAS = {
    "type": "object",
    "required": ["resumo_geral", "departamentos", "prioridades"],
    "properties": {
        "resumo_geral": {"type": "string"},
        "departamentos": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["departamento", "leitura", "ajustar", "implantar", "riscos"],
                "properties": {
                    "departamento": {"type": "string"},
                    "leitura": {"type": "string"},
                    "ajustar": {"type": "array", "items": {"type": "string"}},
                    "implantar": {"type": "array", "items": {"type": "string"}},
                    "riscos": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "prioridades": {"type": "array", "items": {"type": "string"}},
    },
}

PROMPT_ROTINAS = """\
Você é um consultor de processos para o diretor de um escritório de contabilidade que usa o sistema Domínio.
Leia o arquivo {arquivo} com read_file (não rode comandos). Ele traz, por departamento, as rotinas automáticas
do Domínio que estão rodando, as que estão paradas ou mal configuradas (com o motivo) e as oportunidades medidas
no banco (trabalho manual repetido que caberia numa rotina), com contagens e exemplos de empresas.
Escreva em português do Brasil, baseado ESTRITAMENTE no arquivo:
1. resumo_geral: 2 a 4 frases sobre o uso das rotinas automáticas no escritório.
2. departamentos: para cada departamento do arquivo, a leitura (1 a 3 frases), o que ajustar nas rotinas
   existentes (ajustar), o que implantar (implantar, citando a oportunidade e quantas empresas) e os riscos.
3. prioridades: até 5 passos, do que mais rende para o que menos rende.
Oportunidade é indício, não certeza: diga que a lista precisa ser conferida antes de virar rotina.
Nunca invente números, empresas, rotinas ou usuários que não estejam no arquivo e não prometa economia de horas.
"""

PROMPT_BALANCEAMENTO = """\
Você é um consultor de gestão operacional para o diretor de um escritório de contabilidade.
Leia o arquivo {arquivo} com read_file (não rode comandos).
Produza um parecer executivo objetivo em português do Brasil, baseado ESTRITAMENTE nos números do dossiê:
1. resumo_executivo: 2 a 4 frases diretas sobre o equilíbrio do setor, os principais gargalos e a saúde de prazos.
2. destaques: lista dos colaboradores que merecem ação (sobrecarregados, alta carga em dia, atenção de prazo sem sobrecarga, ou quem está absorvendo trabalho de colegas), distinguindo claramente sobrecarga real de atraso recorrente sem excesso de carga.
3. plano_acao: passos concretos de redistribuição ou acompanhamento (citando empresas/grupos e nomes exatamente como no dossiê).
4. riscos: cuidados práticos na transição (ex.: concentração de vencimentos, grupos econômicos, curva de aprendizado).
Nunca invente números, empresas ou colaboradores que não estejam no arquivo.
"""

PROMPT_PERGUNTA = """\
Você é um consultor de gestão operacional para o diretor de um escritório de contabilidade.
Leia o arquivo {arquivo} com read_file (não rode comandos). Ele contém o dossiê do setor, o histórico recente da conversa e a nova pergunta da gestão.
Responda em português claro, conciso e acionável, baseando-se ESTRITAMENTE nos dados do dossiê (nunca invente números ou empresas).
"""


def executar(
    tipo: str,
    contexto: dict,
    pergunta: str = "",
    historico: list[dict] | None = None,
    *,
    modelo: str = MODELO_PADRAO,
    timeout_s: int = 90,
    limpar_historico: bool = True,
) -> dict:
    """Executa a análise no agy sobre um `dossie.json` temporário e devolve o structured_output."""
    if tipo not in TIPOS:
        raise ValueError(f"tipo de análise desconhecido: {tipo}")

    if tipo == "balanceamento_pergunta":
        conteudo = {
            "dossie": contexto,
            "historico": (historico or [])[-MAX_HISTORICO:],
            "pergunta": (pergunta or "").strip()[:MAX_PERGUNTA],
        }
        schema = SCHEMA_PERGUNTA
        prompt_base = PROMPT_PERGUNTA
    elif tipo == "rotinas":
        conteudo = contexto
        schema = SCHEMA_ROTINAS
        prompt_base = PROMPT_ROTINAS
    else:
        conteudo = contexto
        schema = SCHEMA_BALANCEAMENTO
        prompt_base = PROMPT_BALANCEAMENTO

    bruto = json.dumps(conteudo, ensure_ascii=False, indent=2)
    if len(bruto.encode("utf-8")) > MAX_CONTEXTO_BYTES:
        raise ValueError("contexto da análise excede o limite permitido")

    with tempfile.TemporaryDirectory(prefix="extrator-analise-") as tmp:
        caminho = Path(tmp) / "dossie.json"
        caminho.write_text(bruto, encoding="utf-8")
        args = [
            "--print", prompt_base.format(arquivo=str(caminho)),
            "--add-dir", tmp,
            "--model", modelo,
            "--json-schema", json.dumps(schema),
            "--disable-slash-commands",
            "--log-file", f"{tmp}/agy.log",
        ]
        saida = rodar_agy(args, cwd=tmp, timeout_s=timeout_s, limpar_historico=limpar_historico)

    resultado = saida.get("structured_output")
    if not isinstance(resultado, dict):
        raise ErroAgy("resposta do agy sem structured_output")
    return resultado
