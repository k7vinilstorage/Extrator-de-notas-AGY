"""Análises com o agy: Balanceamento de atividades, Rotinas automáticas do Domínio e incidentes
dos robôs que operam o Domínio (o executor de admissões; depois, o das rotinas)."""

from __future__ import annotations

import base64
import binascii
import json
import tempfile
from pathlib import Path

from .agy import MODELO_PADRAO, ErroAgy, rodar_agy

TIPOS = {"balanceamento", "balanceamento_pergunta", "rotinas", "incidente"}
MAX_CONTEXTO_BYTES = 200_000
MAX_PERGUNTA = 600
MAX_HISTORICO = 6
# A foto da tela do incidente (PNG ou JPEG). Uma tela Full HD em PNG fica entre 0,2 e 1,5 MB.
MAX_IMAGEM_BYTES = 4 * 1024 * 1024
ASSINATURAS_DE_IMAGEM = {b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg"}
CATEGORIAS_DE_INCIDENTE = ("empresa", "maquina", "transitorio", "desconhecido")
SEM_ACAO = "nenhuma"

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

SCHEMA_INCIDENTE = {
    "type": "object",
    "required": ["categoria", "acao", "botao", "explicacao", "o_que_fazer", "confianca"],
    "properties": {
        "categoria": {"type": "string", "enum": list(CATEGORIAS_DE_INCIDENTE)},
        "acao": {"type": "string"},
        "botao": {"type": "string"},
        "explicacao": {"type": "string"},
        "o_que_fazer": {"type": "string"},
        "confianca": {"type": "number"},
    },
}

PROMPT_INCIDENTE = """\
Você ajuda um robô que opera o sistema contábil Domínio, no Windows, para um escritório de contabilidade.
Algo não saiu como o robô esperava. Leia com read_file (não rode comandos) o arquivo {arquivo}{foto}.
O arquivo diz qual robô é, a etapa em que ele estava, a mensagem do robô, as janelas abertas no Domínio
(classe, título, texto e botões), a janela que o robô não reconheceu (`problema`, quando há), o fim do log
dele, as tentativas já feitas neste incidente e `acoes_permitidas`: a ÚNICA lista de ações que você pode
escolher, cada uma com os botões aceitos.
Responda em português do Brasil:
1. categoria: "empresa" (falta ou erro no cadastro da empresa ou do empregado), "maquina" (Domínio,
   Windows, rede, sessão, licença), "transitorio" (algo que passa sozinho: lentidão, servidor ocupado)
   ou "desconhecido".
2. acao: o nome de uma das `acoes_permitidas`, ou "nenhuma". Só escolha uma ação se ela resolve o que
   está na tela sem decidir nada pelo escritório; na dúvida, "nenhuma". Nunca repita uma tentativa que
   já falhou.
3. botao: o botão a clicar, exatamente como está em `acoes_permitidas` para a ação escolhida, ou "".
4. explicacao: 1 a 3 frases sobre o que aconteceu, para quem não é técnico.
5. o_que_fazer: o que a pessoa deve conferir ou fazer, em 1 ou 2 frases ("" se nada).
6. confianca: de 0 a 1, o quanto você tem certeza.
Não repita nome de pessoa, CPF ou outro dado pessoal que estiver na tela ou no arquivo.
Nunca invente janelas, botões ou mensagens que não estejam no arquivo ou na foto.
"""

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
    imagem: bytes | None = None,
) -> dict:
    """Executa a análise no agy sobre um `dossie.json` temporário e devolve o structured_output.

    `imagem` (só no `incidente`): a foto da tela, gravada ao lado do dossiê."""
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
    elif tipo == "incidente":
        conteudo = contexto
        schema = SCHEMA_INCIDENTE
        prompt_base = PROMPT_INCIDENTE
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
        extra = {}
        if tipo == "incidente":
            foto = ""
            if imagem:
                tela = Path(tmp) / f"tela{extensao_da_imagem(imagem)}"
                tela.write_bytes(imagem)
                foto = f" e a foto da tela {tela}"
            extra["foto"] = foto
        args = [
            "--print", prompt_base.format(arquivo=str(caminho), **extra),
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
    if tipo == "incidente":
        return conferir_incidente(resultado, contexto)
    return resultado


# --- incidentes -----------------------------------------------------------------

def extensao_da_imagem(dados: bytes) -> str:
    for assinatura, extensao in ASSINATURAS_DE_IMAGEM.items():
        if dados.startswith(assinatura):
            return extensao
    raise ValueError("a imagem do incidente precisa ser PNG ou JPEG")


def ler_imagem(bruto) -> bytes | None:
    """A foto em base64, conferida (tamanho e assinatura). Vazio: sem foto."""
    if not bruto:
        return None
    try:
        dados = base64.b64decode(str(bruto), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("a imagem do incidente não é base64 válido") from None
    if len(dados) > MAX_IMAGEM_BYTES:
        raise ValueError("a imagem do incidente excede o tamanho máximo")
    extensao_da_imagem(dados)
    return dados


def conferir_incidente(resultado: dict, contexto: dict) -> dict:
    """
    O modelo só escolhe dentro de `acoes_permitidas`: ação ou botão fora da lista
    vira "nenhuma" (a explicação fica). Quem decide de novo é quem pediu — o
    painel e o robô conferem outra vez antes de agir.
    """
    permitidas = {}
    for item in contexto.get("acoes_permitidas") or []:
        if isinstance(item, dict) and isinstance(item.get("acao"), str):
            permitidas[item["acao"]] = [str(b) for b in item.get("botoes") or []]
    acao = str(resultado.get("acao") or "").strip()
    botao = str(resultado.get("botao") or "").strip()
    if acao not in permitidas or (permitidas[acao] and botao not in permitidas[acao]):
        acao, botao = SEM_ACAO, ""
    elif not permitidas[acao]:
        botao = ""
    categoria = str(resultado.get("categoria") or "")
    try:
        confianca = min(1.0, max(0.0, float(resultado.get("confianca") or 0)))
    except (TypeError, ValueError):
        confianca = 0.0
    return {
        "categoria": categoria if categoria in CATEGORIAS_DE_INCIDENTE else "desconhecido",
        "acao": acao,
        "botao": botao,
        "explicacao": " ".join(str(resultado.get("explicacao") or "").split())[:600],
        "o_que_fazer": " ".join(str(resultado.get("o_que_fazer") or "").split())[:400],
        "confianca": round(confianca, 2),
    }
