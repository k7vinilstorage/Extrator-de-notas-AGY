"""Contratos societários: leitura dos documentos e redação do contrato a partir de um modelo.

Quem guarda tudo é o painel (documentos, ficha, versões); aqui nada sobrevive ao pedido, além
do resultado em memória por algum tempo. Por isso cada pedido traz o que precisa:

- leitura: os arquivos, o texto do operador, o catálogo de modelos e a ficha que o painel já
  tem (num complemento). Cada arquivo é lido por conta própria (documentos dos sócios, o
  contrato atual numa alteração) e uma última chamada junta tudo numa ficha, aponta dúvidas e
  escolhe até 3 modelos do catálogo.
- redação: os blocos de partida (parágrafos e tabelas, numerados: o modelo na primeira versão, a
  versão atual num ajuste), a ficha, os textos lidos e o pedido. Volta o contrato em blocos, cada
  um com o bloco de partida de onde veio (é por ele que o painel copia a formatação do Word).
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from .admissao.docx import texto_docx
from .admissao.documentos import chamar_agy, preparar_imagem
from .agy import ErroAgy, rodar_agy
from .extracao import Config
from .pdf import contar_paginas, renderizar, texto

TIPOS_DE_ATO = ("abertura", "alteracao", "transformacao", "distrato")
MAX_MODELOS_SUGERIDOS = 3
# Um contrato social antigo pode ter 20 páginas; acima disso só as primeiras.
MAX_PAGINAS = 30
PAGINAS_POR_CHAMADA = 4
# Texto vindo da camada do PDF ou de .docx: acima disso o PDF tem texto de verdade.
MIN_TEXTO_PDF = 200
MAX_TEXTO_DOCUMENTO = 120_000
MAX_CONTEXTO_BYTES = 600_000
MAX_PEDIDO = 4_000
MAX_HISTORICO = 10

_TEXTO = {"type": ["string", "null"]}
_NUMERO = {"type": ["number", "null"]}

PESSOA = {
    "type": "object",
    "properties": {k: _TEXTO for k in (
        "nome", "cpf", "rg", "orgao_emissor", "nascimento", "nacionalidade", "estado_civil",
        "regime_bens", "profissao", "endereco", "filiacao")},
}

SCHEMA_DOCUMENTO = {
    "type": "object",
    "required": ["documentos"],
    "properties": {"documentos": {"type": "array", "items": {
        "type": "object",
        "required": ["tipo", "descricao"],
        "properties": {
            "tipo": {"type": "string"},
            "descricao": {"type": "string"},
            "pessoas": {"type": "array", "items": PESSOA},
            "empresa": {"type": ["object", "null"], "properties": {k: _TEXTO for k in (
                "nome_empresarial", "cnpj", "nire", "endereco", "objeto_social", "capital_social",
                "administracao", "socios_e_cotas")}},
            "texto": _TEXTO,
        },
    }}},
}

ENDERECO = {"type": "object", "properties": {k: _TEXTO for k in (
    "logradouro", "numero", "complemento", "bairro", "municipio", "uf", "cep")}}

FICHA = {
    "type": "object",
    "required": ["empresa", "socios", "administracao"],
    "properties": {
        "empresa": {"type": "object", "properties": {
            **{k: _TEXTO for k in ("nome_empresarial", "nome_fantasia", "natureza_juridica", "cnpj", "nire",
                                    "objeto_social", "data_inicio", "prazo", "porte", "foro",
                                    "integralizacao")},
            "endereco": ENDERECO,
            "capital_social": _NUMERO,
            "cnaes": {"type": "array", "items": {"type": "object", "properties": {
                "codigo": _TEXTO, "descricao": _TEXTO, "principal": {"type": ["boolean", "null"]}}}},
        }},
        "socios": {"type": "array", "items": {"type": "object", "properties": {
            **PESSOA["properties"],
            "cotas": _NUMERO,
            "valor_cotas": _NUMERO,
            "administrador": {"type": ["boolean", "null"]},
            "situacao": _TEXTO,
        }}},
        "administracao": {"type": "object", "properties": {
            "forma": _TEXTO, "pro_labore": _TEXTO, "observacao": _TEXTO}},
        "alteracoes": {"type": "array", "items": {"type": "string"}},
        "observacoes": _TEXTO,
    },
}

SCHEMA_LEITURA = {
    "type": "object",
    "required": ["ficha", "alertas", "modelos"],
    "properties": {
        "ficha": FICHA,
        "alertas": {"type": "array", "items": {"type": "string"}},
        "modelos": {"type": "array", "items": {"type": "object", "required": ["id", "motivo"], "properties": {
            "id": {"type": "string"}, "motivo": {"type": "string"}}}},
    },
}

# O que a redação pode mudar de formatação, e só quando o pedido mandar: o
# alinhamento de cada bloco e a fonte e o tamanho do documento. O painel aplica
# no Word; o resto da formatação é a do modelo, sem exceção.
ALINHAMENTOS = ("justificado", "centro", "esquerda", "direita")
_NOME_DE_FONTE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .\-]{0,59}$")

SCHEMA_REDACAO = {
    "type": "object",
    "required": ["blocos", "resumo", "pendencias"],
    "properties": {
        "blocos": {"type": "array", "items": {"type": "object", "required": ["origem", "tipo"], "properties": {
            "origem": {"type": ["integer", "null"]},
            "tipo": {"type": "string", "enum": ["paragrafo", "tabela"]},
            "texto": _TEXTO,
            "linhas": {"type": ["array", "null"], "items": {"type": "array", "items": {"type": "string"}}},
            "alinhamento": {"type": ["string", "null"], "enum": [*ALINHAMENTOS, None]},
        }}},
        "formatacao": {"type": ["object", "null"], "properties": {
            "fonte": {"type": ["string", "null"]}, "tamanho": {"type": ["number", "null"]}}},
        "resumo": {"type": "array", "items": {"type": "string"}},
        "pendencias": {"type": "array", "items": {"type": "string"}},
    },
}

PROMPT_DOCUMENTO = """\
Leia {arquivos}: páginas de documentos entregues a um escritório de contabilidade no Brasil para
abrir, alterar, transformar ou encerrar uma empresa (documentos pessoais dos sócios, comprovantes de
endereço, contrato social ou alteração já registrada, certidões, requerimentos, cartão CNPJ etc.).
Uma imagem pode ter mais de um documento. Para cada documento, inclua um item em "documentos" com:
- tipo: rg, cnh, cpf, cin, certidao_casamento, certidao_nascimento, comprovante_endereco,
  contrato_social, alteracao_contratual, cartao_cnpj, requerimento, outro.
- descricao: o que é, em poucas palavras e sem nomes nem números.
- pessoas: os dados de cada pessoa do documento, como impressos.
- empresa: num contrato, alteração ou cartão CNPJ, os dados da empresa como impressos (em
  socios_e_cotas, cada sócio com as cotas e o valor; em administracao, quem administra e como).
- texto: só em contrato social, alteração contratual ou outro ato societário, a transcrição integral,
  cláusula por cláusula; null nos demais.
Transcreva exatamente como impresso. Use null para o que não aparecer ou estiver ilegível; não invente.
Só abra os arquivos com read_file; não rode comandos.
"""

DICA_TEXTO_PDF = """\
O arquivo .txt é o texto extraído destas páginas do PDF: use-o para conferir letras e números. Ele já
será guardado como a transcrição, então deixe "texto" null.
"""

PROMPT_LEITURA = """\
Você ajuda o setor societário de um escritório de contabilidade no Brasil. Leia com read_file (não rode
comandos) o arquivo {arquivo}. Ele traz:
- tipo_ato: abertura, alteracao, transformacao ou distrato.
- pedido: o que o operador escreveu sobre a empresa e o que quer fazer.
- leituras: o que foi lido de cada documento enviado (pessoas, empresa, textos de atos já registrados).
- ficha_atual: a ficha que o escritório já conferiu (num complemento). Os campos de
  ficha_atual.informados foram digitados pelo operador: mantenha esses valores como estão.
- catalogo: os modelos de contrato do escritório (id, nome, tipo, natureza, quando_usar).
Responda em português do Brasil:
1. ficha: os dados que o contrato vai usar, juntando o pedido, as leituras e a ficha atual. Numa
   alteração, a empresa e os sócios como ficarão DEPOIS do ato; em alteracoes, cada mudança em uma
   frase; em socios[].situacao, "ingressa", "retira-se" ou "permanece". Valores em reais como número
   (capital_social 10000.0). CPF e CNPJ com a pontuação. Use null para o que ninguém informou; não
   invente nem deduza (não escolha CNAE, capital ou administrador que o pedido não diga).
2. alertas: divergências entre documentos e o pedido, ou dúvidas que o operador precisa resolver, uma
   frase cada (sem repetir CPF ou documento; o nome da pessoa pode).
3. modelos: até {maximo} ids do catalogo que mais se encaixam, do melhor para o pior, cada um com o
   motivo em uma frase. Só ids que existem no catálogo; lista vazia se nenhum servir.
"""

PROMPT_REDACAO = """\
Você redige contratos societários para um escritório de contabilidade no Brasil. Leia com read_file
(não rode comandos) o arquivo {arquivo}. Ele traz:
- tipo_ato, ficha (os dados da empresa e dos sócios, já conferidos pelo escritório) e textos (o texto
  de atos já registrados, numa alteração).
- modelo: o documento de partida em blocos numerados (i), cada um um parágrafo (texto) ou uma
  tabela (linhas). **texto** é negrito. Com ajuste false, é o contrato modelo do escritório; com
  ajuste true, é a versão atual do contrato, já preenchida.
- pedido: o que o operador pediu agora; historico: os pedidos anteriores, do mais antigo ao mais novo.
Escreva o contrato completo em "blocos", na ordem:
- Mantenha a redação, a ordem e a numeração das cláusulas do modelo. Com ajuste false, mude só o
  necessário para o caso: dados da empresa e dos sócios, quadro societário, cotas, administração e o
  que o pedido mandar. Com ajuste true, mude SÓ o que o pedido pede e repita o resto como está.
- origem: o i do bloco do modelo de onde o texto veio, ou o do bloco do modelo mais parecido; null
  só para um bloco sem nada parecido no modelo.
- tipo "paragrafo" com texto, ou "tabela" com linhas (lista de células); mantenha **negrito**.
- Siga o modelo à risca: o painel copia a formatação do Word de cada bloco de origem (fonte, tamanho,
  recuo, numeração). Não acrescente título, numeração, maiúsculas nem negrito que o modelo não tem.
- Formatação só quando o pedido mandar: em "alinhamento", justificado, centro, esquerda ou direita
  para os blocos que devem mudar (null nos demais; "justifique o texto" vale para todo bloco de texto
  corrido, não para títulos centralizados); em "formatacao", a fonte (nome, ex.: "Arial") e o tamanho
  em pontos do documento todo, ou null. Outra formatação pedida (cor, espaçamento, margem) não é
  possível: diga em resumo que não foi aplicada.
- Não deixe lacunas do modelo ("____", "[NOME]", "xxx"): onde falta o dado, escreva [PENDENTE: o que
  falta] e cite em pendencias. Linhas de assinatura ("______") não são lacunas: mantenha.
- Não invente dados que não estão na ficha nem no pedido.
Em resumo, cada mudança feita em relação ao modelo, uma frase cada.
"""


class ContextoInvalido(ValueError):
    pass


# --- leitura -----------------------------------------------------------------------

def _paginas(caminho: Path, destino: Path) -> tuple[list[list[Path]], str | None, list[str]]:
    """Os grupos de páginas para o agy, o texto da camada do PDF (se tiver) e avisos."""
    avisos = []
    if caminho.suffix.lower() != ".pdf":
        return [[preparar_imagem(caminho, destino)]], None, avisos
    total = contar_paginas(caminho)
    indices = list(range(min(total, MAX_PAGINAS)))
    if total > MAX_PAGINAS:
        avisos.append(f"PDF com {total} páginas: só as {MAX_PAGINAS} primeiras foram lidas")
    camada = texto(caminho, indices)
    imagens = renderizar(caminho, destino, indices)
    grupos = []
    for n, i in enumerate(range(0, len(imagens), PAGINAS_POR_CHAMADA)):
        grupo = imagens[i:i + PAGINAS_POR_CHAMADA]
        trecho = texto(caminho, indices[i:i + PAGINAS_POR_CHAMADA])
        if len(trecho.strip()) >= MIN_TEXTO_PDF // 4:
            arquivo = destino / f"texto-{n}.txt"
            arquivo.write_text(trecho, encoding="utf-8")
            grupo = [*grupo, arquivo]
        grupos.append(grupo)
    return grupos, (camada if len(camada.strip()) >= MIN_TEXTO_PDF else None), avisos


def ler_documento(caminho: Path, nome: str, config: Config) -> dict:
    """O que um arquivo traz. Um .docx vira texto, sem o agy."""
    if caminho.suffix.lower() == ".docx":
        conteudo = texto_docx(caminho)[:MAX_TEXTO_DOCUMENTO]
        return {"arquivo": nome, "status": "ok", "avisos": [], "documentos": [
            {"tipo": "texto_docx", "descricao": "documento do Word", "pessoas": [], "empresa": None,
             "texto": conteudo}]}
    with tempfile.TemporaryDirectory(prefix="extrator-contrato-") as tmp:
        grupos, camada, avisos = _paginas(caminho, Path(tmp))
        prompt = PROMPT_DOCUMENTO + (DICA_TEXTO_PDF if camada else "")
        documentos = []
        for grupo in grupos:
            lidos = chamar_agy(grupo, prompt, SCHEMA_DOCUMENTO, config).get("documentos") or []
            documentos += [d for d in lidos if isinstance(d, dict)]
    if camada:
        # O texto de verdade do PDF vale mais que uma transcrição: vai num item só.
        for d in documentos:
            d["texto"] = None
        documentos.append({"tipo": "texto_pdf", "descricao": "texto do PDF", "pessoas": [],
                           "empresa": None, "texto": camada[:MAX_TEXTO_DOCUMENTO]})
    for d in documentos:
        if isinstance(d.get("texto"), str):
            d["texto"] = d["texto"][:MAX_TEXTO_DOCUMENTO]
    if not documentos:
        avisos.append("nenhum documento encontrado no arquivo")
    return {"arquivo": nome, "status": "ok", "avisos": avisos, "documentos": documentos}


def textos_das_leituras(leituras: list[dict]) -> list[dict]:
    """Os textos integrais (atos registrados, .docx): é o que a redação recebe depois."""
    return [{"arquivo": l["arquivo"], "tipo": d.get("tipo"), "texto": d["texto"]}
            for l in leituras for d in l.get("documentos") or []
            if isinstance(d.get("texto"), str) and d["texto"].strip()]


def _sem_texto(leituras: list[dict]) -> list[dict]:
    """As leituras sem o texto integral, que vai à parte (e é grande)."""
    return [{**l, "documentos": [{**d, "texto": None} for d in l.get("documentos") or []]} for l in leituras]


def validar_catalogo(catalogo) -> list[dict]:
    if not isinstance(catalogo, list):
        raise ContextoInvalido("catalogo deve ser uma lista")
    limpo = []
    for m in catalogo:
        if not isinstance(m, dict) or not str(m.get("id") or "").strip():
            raise ContextoInvalido("cada modelo do catálogo precisa de id")
        limpo.append({k: str(m.get(k) or "")[:600] for k in ("id", "nome", "tipo", "natureza", "quando_usar")})
    return limpo


def _rodar(prompt: str, conteudo: dict, schema: dict, config: Config) -> dict:
    bruto = json.dumps(conteudo, ensure_ascii=False, indent=1)
    if len(bruto.encode("utf-8")) > MAX_CONTEXTO_BYTES:
        raise ContextoInvalido("o pedido excede o tamanho máximo")
    with tempfile.TemporaryDirectory(prefix="extrator-contrato-") as tmp:
        caminho = Path(tmp) / "dossie.json"
        caminho.write_text(bruto, encoding="utf-8")
        args = ["--print", prompt.format(arquivo=str(caminho), maximo=MAX_MODELOS_SUGERIDOS), "--add-dir", tmp,
                "--model", config.modelo, "--json-schema", json.dumps(schema),
                "--disable-slash-commands", "--log-file", f"{tmp}/agy.log"]
        saida = rodar_agy(args, cwd=tmp, timeout_s=config.timeout_s * 3,
                          limpar_historico=config.limpar_historico)
    resultado = saida.get("structured_output")
    if not isinstance(resultado, dict):
        raise ErroAgy("resposta do agy sem structured_output")
    return resultado


def consolidar(tipo_ato: str, pedido: str | None, leituras: list[dict], ficha_atual: dict | None,
               catalogo: list[dict], config: Config) -> dict:
    """A ficha, os alertas e os modelos sugeridos, a partir de tudo o que foi lido."""
    conteudo = {"tipo_ato": tipo_ato, "pedido": pedido or "", "leituras": _sem_texto(leituras),
                "textos": textos_das_leituras(leituras), "ficha_atual": ficha_atual, "catalogo": catalogo}
    resultado = _rodar(PROMPT_LEITURA, conteudo, SCHEMA_LEITURA, config)
    ids = {m["id"] for m in catalogo}
    modelos, vistos = [], set()
    for m in resultado.get("modelos") or []:
        mid = str((m or {}).get("id") or "")
        if mid in ids and mid not in vistos:
            vistos.add(mid)
            modelos.append({"id": mid, "motivo": " ".join(str(m.get("motivo") or "").split())[:400]})
    ficha = resultado.get("ficha") if isinstance(resultado.get("ficha"), dict) else {}
    return {
        "ficha": ficha,
        "alertas": [" ".join(str(a).split())[:400] for a in resultado.get("alertas") or [] if str(a).strip()][:20],
        "modelos": modelos[:MAX_MODELOS_SUGERIDOS],
    }


# --- redação -----------------------------------------------------------------------

def validar_blocos(blocos, nome: str) -> list[dict]:
    if not isinstance(blocos, list) or not blocos:
        raise ContextoInvalido(f"{nome} deve ser uma lista de blocos")
    limpos = []
    for b in blocos:
        if not isinstance(b, dict) or b.get("tipo") not in ("paragrafo", "tabela"):
            raise ContextoInvalido(f"bloco inválido em {nome}")
        item = {"i": b.get("i"), "tipo": b["tipo"]}
        if b["tipo"] == "tabela":
            item["linhas"] = [[str(c) for c in linha] for linha in b.get("linhas") or [] if isinstance(linha, list)]
        else:
            item["texto"] = str(b.get("texto") or "")
        limpos.append(item)
    return limpos


def conferir_redacao(resultado: dict, modelo: list[dict]) -> dict:
    """Origem fora do modelo vira null; bloco vazio sai; sem blocos é erro."""
    validos = {b["i"] for b in modelo if isinstance(b.get("i"), int)}
    blocos = []
    for b in resultado.get("blocos") or []:
        if not isinstance(b, dict):
            continue
        origem = b.get("origem")
        origem = origem if isinstance(origem, int) and not isinstance(origem, bool) and origem in validos else None
        alinhamento = b.get("alinhamento") if b.get("alinhamento") in ALINHAMENTOS else None
        extra = {"alinhamento": alinhamento} if alinhamento else {}
        if b.get("tipo") == "tabela":
            linhas = [[str(c) for c in linha] for linha in b.get("linhas") or [] if isinstance(linha, list)]
            if linhas:
                blocos.append({"origem": origem, "tipo": "tabela", "linhas": linhas, **extra})
        else:
            texto_bloco = str(b.get("texto") or "")
            if texto_bloco.strip():
                blocos.append({"origem": origem, "tipo": "paragrafo", "texto": texto_bloco, **extra})
    if not blocos:
        raise ErroAgy("a redação voltou sem nenhum bloco")
    def frases(lista):
        return [" ".join(str(x).split())[:400] for x in lista or [] if str(x).strip()][:40]
    saida = {"blocos": blocos, "resumo": frases(resultado.get("resumo")),
             "pendencias": frases(resultado.get("pendencias"))}
    formatacao = _formatacao(resultado.get("formatacao"))
    if formatacao:
        saida["formatacao"] = formatacao
    return saida


def _formatacao(pedida) -> dict:
    """Fonte (nome simples) e tamanho (6 a 36 pt) do documento, só o que vale."""
    if not isinstance(pedida, dict):
        return {}
    saida = {}
    fonte = pedida.get("fonte")
    if isinstance(fonte, str) and _NOME_DE_FONTE.match(fonte.strip()):
        saida["fonte"] = fonte.strip()
    tamanho = pedida.get("tamanho")
    if isinstance(tamanho, (int, float)) and not isinstance(tamanho, bool) and 6 <= tamanho <= 36:
        saida["tamanho"] = tamanho
    return saida


def redigir(corpo: dict, config: Config) -> dict:
    tipo_ato = corpo["tipo_ato"]
    modelo = corpo["modelo"]
    conteudo = {
        "tipo_ato": tipo_ato,
        "ficha": corpo.get("ficha") or {},
        "textos": corpo.get("textos") or [],
        "modelo": modelo,
        "ajuste": bool(corpo.get("ajuste")),
        "pedido": corpo.get("pedido") or "",
        "historico": corpo.get("historico") or [],
    }
    return conferir_redacao(_rodar(PROMPT_REDACAO, conteudo, SCHEMA_REDACAO, config), modelo)


def validar_redacao(corpo) -> dict:
    """O corpo do POST /contratos/redacoes, conferido (levanta ContextoInvalido)."""
    if not isinstance(corpo, dict):
        raise ContextoInvalido("corpo deve ser um objeto JSON")
    tipo = str(corpo.get("tipo_ato") or "")
    if tipo not in TIPOS_DE_ATO:
        raise ContextoInvalido(f"tipo_ato inválido (use {', '.join(TIPOS_DE_ATO)})")
    modelo = validar_blocos(corpo.get("modelo"), "modelo")
    if not isinstance(corpo.get("ficha") or {}, dict):
        raise ContextoInvalido("ficha deve ser um objeto")
    textos = corpo.get("textos") or []
    if not isinstance(textos, list):
        raise ContextoInvalido("textos deve ser uma lista")
    historico = [str(h)[:MAX_PEDIDO] for h in (corpo.get("historico") or []) if str(h).strip()][-MAX_HISTORICO:]
    limpo = {"tipo_ato": tipo, "modelo": modelo, "ajuste": bool(corpo.get("ajuste")), "ficha": corpo.get("ficha") or {},
             "textos": textos, "pedido": str(corpo.get("pedido") or "")[:MAX_PEDIDO], "historico": historico}
    if len(json.dumps(limpo, ensure_ascii=False).encode("utf-8")) > MAX_CONTEXTO_BYTES:
        raise ContextoInvalido("o pedido excede o tamanho máximo")
    return limpo
