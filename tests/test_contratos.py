"""Contratos societários: leitura, sugestão de modelos e redação (agy dublado)."""

import io
import json
import time
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from extrator_agy import api, contratos
from extrator_agy.agy import ErroAgy
from extrator_agy.extracao import Config

AUTH = {"Authorization": "Bearer segredo-de-teste"}
CATALOGO = [{"id": "m1", "nome": "LTDA dois sócios", "tipo": "abertura", "natureza": "LTDA",
             "quando_usar": "abertura com dois ou mais sócios"},
            {"id": "m2", "nome": "SLU", "tipo": "abertura", "natureza": "SLU", "quando_usar": "sócio único"}]
MODELO = [{"i": 0, "tipo": "paragrafo", "texto": "**CONTRATO SOCIAL DE [NOME]**"},
          {"i": 1, "tipo": "paragrafo", "texto": "Cláusula 1ª O capital é de R$ ____."},
          {"i": 2, "tipo": "tabela", "linhas": [["Sócio", "Cotas"], ["", ""]]}]


def _docx(texto: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document><w:body><w:p><w:r><w:t>{texto}</w:t></w:r></w:p></w:body></w:document>')
    return buf.getvalue()


def _jpg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buf, "JPEG")
    return buf.getvalue()


def _esperar(cliente, url):
    for _ in range(100):
        estado = cliente.get(url, headers=AUTH).json()
        if estado["status"] != "processando":
            return estado
        time.sleep(0.02)
    pytest.fail("não terminou")


@pytest.fixture
def agy(monkeypatch):
    """Dublê do agy: documento (imagem), consolidação e redação, pela forma do pedido."""
    chamadas = []

    def chamar(arquivos, prompt, schema, config):
        chamadas.append(("documento", [a.suffix for a in arquivos]))
        return {"documentos": [{"tipo": "rg", "descricao": "RG", "pessoas": [{"nome": "ANA PRADO", "cpf": "123"}],
                                "empresa": None, "texto": None}]}

    def rodar(args, cwd, timeout_s, limpar_historico=False):
        prompt = args[1]
        if "redige contratos" in prompt:
            chamadas.append(("redacao", None))
            return {"structured_output": {
                "blocos": [{"origem": 0, "tipo": "paragrafo", "texto": "**CONTRATO SOCIAL DE ALFA LTDA**"},
                           {"origem": 99, "tipo": "paragrafo", "texto": "Cláusula nova."},
                           {"origem": 1, "tipo": "paragrafo", "texto": "   "},
                           {"origem": 2, "tipo": "tabela", "linhas": [["Sócio", "Cotas"], ["Ana", "100"]]}],
                "resumo": ["Nome da empresa preenchido."], "pendencias": []}}
        chamadas.append(("leitura", None))
        return {"structured_output": {
            "ficha": {"empresa": {"nome_empresarial": "ALFA LTDA"}, "socios": [{"nome": "ANA PRADO"}],
                      "administracao": {"forma": "isolada"}},
            "alertas": ["O pedido não diz o capital."],
            "modelos": [{"id": "m1", "motivo": "dois sócios"}, {"id": "zz", "motivo": "inventado"},
                        {"id": "m1", "motivo": "repetido"}]}}

    monkeypatch.setattr(contratos, "chamar_agy", chamar)
    monkeypatch.setattr(contratos, "rodar_agy", rodar)
    return chamadas


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(api, "faxinar", lambda *a: pytest.fail("faxina rodou com EXTRATOR_FAXINA=0"))
    return TestClient(api.app)


def test_leitura_le_cada_arquivo_e_sugere_so_modelos_do_catalogo(cliente, agy):
    r = cliente.post("/contratos/leituras", headers=AUTH,
                     files=[("arquivos", ("rg.jpg", _jpg())), ("arquivos", ("atual.docx", _docx("CLÁUSULA 1ª")))],
                     data={"texto": "abrir a Alfa com a Ana e o Bruno",
                           "contexto": json.dumps({"tipo_ato": "abertura", "catalogo": CATALOGO})})
    assert r.status_code == 202
    estado = _esperar(cliente, f"/contratos/leituras/{r.json()['id']}")
    assert estado["status"] == "concluido", estado
    res = estado["resultado"]
    assert res["modelos"] == [{"id": "m1", "motivo": "dois sócios"}]
    assert res["ficha"]["empresa"]["nome_empresarial"] == "ALFA LTDA"
    assert res["alertas"] == ["O pedido não diz o capital."]
    # O .docx virou texto sem passar pelo agy; a imagem foi ao agy uma vez.
    assert [c[0] for c in agy] == ["documento", "leitura"]
    assert res["textos"] == [{"arquivo": "atual.docx", "tipo": "texto_docx", "texto": "CLÁUSULA 1ª"}]
    assert all(d["texto"] is None for l in res["leituras"] for d in l["documentos"])
    assert estado["concluidos"] == 2
    # Apagar some.
    assert cliente.delete(f"/contratos/leituras/{r.json()['id']}", headers=AUTH).status_code == 204
    assert cliente.get(f"/contratos/leituras/{r.json()['id']}", headers=AUTH).status_code == 404


def test_leitura_recusa_pedido_ruim(cliente, agy):
    def post(**data):
        return cliente.post("/contratos/leituras", headers=AUTH, data=data).status_code
    assert post(contexto=json.dumps({"tipo_ato": "fusao", "catalogo": []}), texto="x") == 400
    assert post(contexto="{", texto="x") == 400
    assert post(contexto=json.dumps({"tipo_ato": "abertura", "catalogo": [{"nome": "sem id"}]}), texto="x") == 400
    assert post(contexto=json.dumps({"tipo_ato": "abertura", "catalogo": []})) == 400  # sem nada para ler
    assert cliente.post("/contratos/leituras", data={"texto": "x"}).status_code == 401
    assert agy == []


def test_sem_login_vira_erro_da_leitura(cliente, monkeypatch, agy):
    def sem_login(*a, **k):
        raise ErroAgy(api.DICA_LOGIN)
    monkeypatch.setattr(contratos, "chamar_agy", sem_login)
    r = cliente.post("/contratos/leituras", headers=AUTH, files=[("arquivos", ("rg.jpg", _jpg()))],
                     data={"contexto": json.dumps({"tipo_ato": "abertura", "catalogo": CATALOGO})})
    estado = _esperar(cliente, f"/contratos/leituras/{r.json()['id']}")
    assert estado["status"] == "erro" and estado["erro"].startswith("falha no agy")


def test_redacao_confere_a_origem_e_tira_bloco_vazio(cliente, agy):
    r = cliente.post("/contratos/redacoes", headers=AUTH, json={
        "tipo_ato": "abertura", "modelo": MODELO, "ficha": {"empresa": {"nome_empresarial": "ALFA LTDA"}},
        "pedido": "", "historico": ["primeiro"]})
    assert r.status_code == 202
    estado = _esperar(cliente, f"/contratos/redacoes/{r.json()['id']}")
    assert estado["status"] == "concluido", estado
    blocos = estado["resultado"]["blocos"]
    assert [b["origem"] for b in blocos] == [0, None, 2]
    assert blocos[2]["linhas"][1] == ["Ana", "100"]
    assert estado["resultado"]["resumo"] == ["Nome da empresa preenchido."]
    # Uma leitura não é consultada como redação.
    assert cliente.get(f"/contratos/leituras/{r.json()['id']}", headers=AUTH).status_code == 404


def test_redacao_recusa_corpo_ruim(cliente, agy):
    def post(corpo):
        return cliente.post("/contratos/redacoes", headers=AUTH, json=corpo).status_code
    assert post({"tipo_ato": "abertura", "modelo": []}) == 400
    assert post({"tipo_ato": "x", "modelo": MODELO}) == 400
    assert post({"tipo_ato": "abertura", "modelo": [{"tipo": "imagem"}]}) == 400
    grande = [{"i": i, "tipo": "paragrafo", "texto": "x" * 10_000} for i in range(80)]
    assert post({"tipo_ato": "abertura", "modelo": grande}) == 413
    assert agy == []


def test_conferir_redacao_sem_bloco_e_erro():
    with pytest.raises(ErroAgy):
        contratos.conferir_redacao({"blocos": [{"origem": 1, "tipo": "paragrafo", "texto": ""}]}, MODELO)


def test_origem_booleana_nao_vale_como_indice():
    r = contratos.conferir_redacao({"blocos": [{"origem": True, "tipo": "paragrafo", "texto": "a"}]}, MODELO)
    assert r["blocos"][0]["origem"] is None


def test_documento_docx_nao_vai_ao_agy(tmp_path, monkeypatch):
    monkeypatch.setattr(contratos, "chamar_agy", lambda *a: pytest.fail("chamou o agy"))
    caminho = tmp_path / "a.docx"
    caminho.write_bytes(_docx("texto"))
    lido = contratos.ler_documento(caminho, "a.docx", Config())
    assert lido["documentos"][0]["texto"] == "texto"


def test_redacao_repassa_so_a_formatacao_que_vale():
    r = contratos.conferir_redacao({
        "blocos": [{"origem": 0, "tipo": "paragrafo", "texto": "a", "alinhamento": "justificado"},
                   {"origem": 1, "tipo": "paragrafo", "texto": "b", "alinhamento": "diagonal"},
                   {"origem": 2, "tipo": "tabela", "linhas": [["x"]], "alinhamento": "centro"}],
        "formatacao": {"fonte": "Arial", "tamanho": 12}}, MODELO)
    assert [b.get("alinhamento") for b in r["blocos"]] == ["justificado", None, "centro"]
    assert r["formatacao"] == {"fonte": "Arial", "tamanho": 12}
    ruim = contratos.conferir_redacao({"blocos": [{"origem": 0, "tipo": "paragrafo", "texto": "a"}],
                                       "formatacao": {"fonte": 'Arial"/>', "tamanho": 400}}, MODELO)
    assert "formatacao" not in ruim and "alinhamento" not in ruim["blocos"][0]
    assert "alinhamento" in contratos.SCHEMA_REDACAO["properties"]["blocos"]["items"]["properties"]
    assert "Siga o modelo à risca" in contratos.PROMPT_REDACAO
