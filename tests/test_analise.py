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
