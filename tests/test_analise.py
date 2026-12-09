"""Testes dos endpoints /analises (Balanceamento com AGy) no Extrator-AGY."""

import os
import time

os.environ.setdefault("EXTRATOR_API_TOKEN", "token-teste-analise")

from fastapi.testclient import TestClient

from extrator_agy import analise, api


def test_analise_balanceamento_e_followup(monkeypatch):
    chamadas = []

    def _rodar_fake(args, cwd, timeout_s, limpar_historico=False):
        chamadas.append(args)
        if "pergunta" in args[1].lower() or "histórico" in args[1].lower():
            return {"status": "SUCCESS", "response": "ok", "structured_output": {"resposta": "Carla absorve melhor."}}
        return {
            "status": "SUCCESS",
            "response": "ok",
            "structured_output": {
                "resumo_executivo": "Setor Fiscal concentrado em Ana.",
                "destaques": [{"colaborador": "Ana", "leitura": "Sobrecarga", "acao": "Mover Grupo Alfa"}],
                "plano_acao": ["Transferir Grupo Alfa para Carla"],
                "riscos": ["Acompanhar ISS"],
            },
        }

    monkeypatch.setattr(analise, "rodar_agy", _rodar_fake)
    headers = {"Authorization": f"Bearer {api.TOKEN}"}
    cliente = TestClient(api.app)

    # Sem token -> 401
    assert cliente.post("/analises", json={"tipo": "balanceamento", "contexto": {}}).status_code == 401

    # Tipo inválido -> 400
    assert cliente.post("/analises", headers=headers, json={"tipo": "desconhecido", "contexto": {}}).status_code == 400

    # Parecer completo
    r = cliente.post("/analises", headers=headers, json={
        "tipo": "balanceamento",
        "contexto": {"setor": "Fiscal", "colaboradores": [{"nome": "Ana", "carga_ponderada": 40}]},
    })
    assert r.status_code == 202
    aid = r.json()["id"]

    estado = None
    for _ in range(30):
        estado = cliente.get(f"/analises/{aid}", headers=headers).json()
        if estado["status"] in ("pronto", "erro"):
            break
        time.sleep(0.02)
    assert estado["status"] == "pronto"
    assert estado["resultado"]["resumo_executivo"] == "Setor Fiscal concentrado em Ana."

    # Pergunta de acompanhamento
    r2 = cliente.post("/analises", headers=headers, json={
        "tipo": "balanceamento_pergunta",
        "contexto": {"setor": "Fiscal"},
        "pergunta": "Quem absorve melhor?",
        "historico": [],
    })
    assert r2.status_code == 202
    aid2 = r2.json()["id"]
    for _ in range(30):
        estado2 = cliente.get(f"/analises/{aid2}", headers=headers).json()
        if estado2["status"] in ("pronto", "erro"):
            break
        time.sleep(0.02)
    assert estado2["status"] == "pronto"
    assert estado2["resultado"]["resposta"] == "Carla absorve melhor."
    assert len(chamadas) == 2

    # Id inexistente -> 404
    assert cliente.get("/analises/00000000000000000000000000000000", headers=headers).status_code == 404


def test_analise_de_rotinas_automaticas(monkeypatch):
    chamadas = []

    def _rodar_fake(args, cwd, timeout_s, limpar_historico=False):
        chamadas.append(args)
        return {
            "status": "SUCCESS",
            "response": "ok",
            "structured_output": {
                "resumo_geral": "A Folha concentra as rotinas; a Contabilidade não tem nenhuma.",
                "departamentos": [{
                    "departamento": "Departamento Pessoal",
                    "leitura": "Três rotinas nunca rodaram.",
                    "ajustar": ["Mudar o dia 24 para um dia útil"],
                    "implantar": ["Folha sem alteração para 18 empresas"],
                    "riscos": ["A rotina exige o Domínio aberto"],
                }],
                "prioridades": ["Ajustar o fechamento da DCTFWeb"],
            },
        }

    monkeypatch.setattr(analise, "rodar_agy", _rodar_fake)
    headers = {"Authorization": f"Bearer {api.TOKEN}"}
    cliente = TestClient(api.app)
    r = cliente.post("/analises", headers=headers, json={
        "tipo": "rotinas",
        "contexto": {"departamentos": [{"departamento": "Departamento Pessoal", "ajustar": [{"rotina": "X"}]}]},
    })
    assert r.status_code == 202
    aid = r.json()["id"]
    for _ in range(30):
        estado = cliente.get(f"/analises/{aid}", headers=headers).json()
        if estado["status"] in ("pronto", "erro"):
            break
        time.sleep(0.02)
    assert estado["status"] == "pronto"
    assert estado["resultado"]["departamentos"][0]["implantar"] == ["Folha sem alteração para 18 empresas"]
    prompt = chamadas[0][1]
    assert "rotinas automáticas" in prompt.lower()
    esquema = chamadas[0][chamadas[0].index("--json-schema") + 1]
    assert "prioridades" in esquema and "departamentos" in esquema


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _esperar(cliente, headers, aid):
    estado = None
    for _ in range(50):
        estado = cliente.get(f"/analises/{aid}", headers=headers).json()
        if estado["status"] in ("pronto", "erro"):
            break
        time.sleep(0.02)
    return estado


CONTEXTO_INCIDENTE = {
    "robo": "executor de admissões",
    "etapa": "importacao",
    "mensagem": "janela desconhecida durante a importação",
    "problema": {"classe": "#32770", "titulo": "Atenção", "texto": "Arquivo em uso", "botoes": ["OK"]},
    "acoes_permitidas": [
        {"acao": "fechar_janela", "descricao": "clicar num botão da janela do problema", "botoes": ["OK"]},
        {"acao": "nenhuma", "descricao": "não fazer nada", "botoes": []},
    ],
}


def test_incidente_le_a_foto_e_so_escolhe_acao_permitida(monkeypatch):
    import base64

    vistos = {}

    def _rodar_fake(args, cwd, timeout_s, limpar_historico=False):
        from pathlib import Path
        vistos["prompt"] = args[1]
        vistos["arquivos"] = sorted(p.name for p in Path(cwd).iterdir())
        vistos["tela"] = (Path(cwd) / "tela.png").read_bytes()
        return {"status": "SUCCESS", "response": "ok", "structured_output": {
            "categoria": "maquina", "acao": "fechar_janela", "botao": "OK",
            "explicacao": "  O Domínio avisou que o arquivo estava em uso.  ", "o_que_fazer": "", "confianca": 1.7}}

    monkeypatch.setattr(analise, "rodar_agy", _rodar_fake)
    headers = {"Authorization": f"Bearer {api.TOKEN}"}
    cliente = TestClient(api.app)
    r = cliente.post("/analises", headers=headers, json={
        "tipo": "incidente", "contexto": CONTEXTO_INCIDENTE, "imagem": base64.b64encode(PNG).decode()})
    assert r.status_code == 202
    estado = _esperar(cliente, headers, r.json()["id"])
    assert estado["status"] == "pronto", estado
    assert estado["resultado"] == {"categoria": "maquina", "acao": "fechar_janela", "botao": "OK",
                                   "explicacao": "O Domínio avisou que o arquivo estava em uso.",
                                   "o_que_fazer": "", "confianca": 1.0}
    assert vistos["tela"] == PNG
    assert vistos["arquivos"] == ["dossie.json", "tela.png"] or "agy.log" in vistos["arquivos"]
    assert "tela.png" in vistos["prompt"] and "acoes_permitidas" in vistos["prompt"]


def test_incidente_com_acao_ou_botao_fora_da_lista_vira_nenhuma():
    base = {"categoria": "empresa", "explicacao": "x", "o_que_fazer": "y", "confianca": 0.5}
    fora = analise.conferir_incidente({**base, "acao": "reiniciar_windows", "botao": ""}, CONTEXTO_INCIDENTE)
    assert (fora["acao"], fora["botao"]) == ("nenhuma", "")
    sim = analise.conferir_incidente({**base, "acao": "fechar_janela", "botao": "Sim"}, CONTEXTO_INCIDENTE)
    assert (sim["acao"], sim["botao"]) == ("nenhuma", "")
    assert sim["explicacao"] == "x"  # a explicação fica
    estranha = analise.conferir_incidente({**base, "categoria": "outra", "acao": "nenhuma", "botao": "OK",
                                           "confianca": "muita"}, CONTEXTO_INCIDENTE)
    assert (estranha["categoria"], estranha["botao"], estranha["confianca"]) == ("desconhecido", "", 0.0)


def test_incidente_recusa_imagem_que_nao_e_png_nem_jpeg_e_imagem_em_outro_tipo(monkeypatch):
    import base64

    monkeypatch.setattr(analise, "rodar_agy", lambda *a, **k: {})
    headers = {"Authorization": f"Bearer {api.TOKEN}"}
    cliente = TestClient(api.app)
    html = base64.b64encode(b"<html>oi</html>").decode()
    assert cliente.post("/analises", headers=headers, json={
        "tipo": "incidente", "contexto": CONTEXTO_INCIDENTE, "imagem": html}).status_code == 400
    assert cliente.post("/analises", headers=headers, json={
        "tipo": "incidente", "contexto": CONTEXTO_INCIDENTE, "imagem": "não é base64"}).status_code == 400
    grande = base64.b64encode(PNG + b"\x00" * analise.MAX_IMAGEM_BYTES).decode()
    assert cliente.post("/analises", headers=headers, json={
        "tipo": "incidente", "contexto": CONTEXTO_INCIDENTE, "imagem": grande}).status_code == 413
    assert cliente.post("/analises", headers=headers, json={
        "tipo": "rotinas", "contexto": {}, "imagem": base64.b64encode(PNG).decode()}).status_code == 400


def test_incidente_sem_foto_nao_cita_a_tela(monkeypatch):
    vistos = {}

    def _rodar_fake(args, cwd, timeout_s, limpar_historico=False):
        vistos["prompt"] = args[1]
        return {"status": "SUCCESS", "response": "ok", "structured_output": {
            "categoria": "transitorio", "acao": "nenhuma", "botao": "", "explicacao": "e",
            "o_que_fazer": "", "confianca": 0.4}}

    monkeypatch.setattr(analise, "rodar_agy", _rodar_fake)
    resultado = analise.executar("incidente", CONTEXTO_INCIDENTE)
    assert resultado["acao"] == "nenhuma"
    assert "foto" not in vistos["prompt"].split("dossie.json")[1].split("\n")[0]
