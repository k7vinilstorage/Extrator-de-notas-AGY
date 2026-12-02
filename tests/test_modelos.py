"""Modelo do agy escolhido pelo painel e a troca quando ele some."""

import json
import stat
import threading

import pytest
from fastapi.testclient import TestClient

from extrator_agy import agy, api
from extrator_agy.modelos import ErroModelos, Modelos, ler_lista, substituto

LISTA = ["Gemini 4 Neon (High)", "Gemini 4 Neon (Low)", "Gemini 4 Carbon (Low)", "Orchestrator (Neon)",
         "Claude Opus 5.5 (Low)"]
SAIDA_MODELS = "Fetching available models...\ngemini-4-neon-high\tGemini 4 Neon (High)\n" \
               "gemini-4-neon-low\tGemini 4 Neon (Low)\nclaude-opus-5-5-low\tClaude Opus 5.5 (Low)\n"
ERRO = ('invalid model selection (--model "Gemini 3.8 Flash (Low)" --effort ""): model Gemini 3.8 Flash (Low) '
        "is not recognized as a known model or custom model in settings\nAvailable models:\n"
        "  Gemini 4 Neon (High)\n  Gemini 4 Neon (Low)\n  Claude Opus 5.5 (Low)")


def test_le_a_lista_do_agy_models_e_a_do_erro():
    assert ler_lista(SAIDA_MODELS) == ["Gemini 4 Neon (High)", "Gemini 4 Neon (Low)", "Claude Opus 5.5 (Low)"]
    assert ler_lista(ERRO) == ["Gemini 4 Neon (High)", "Gemini 4 Neon (Low)", "Claude Opus 5.5 (Low)"]
    assert ler_lista("") == []


def test_substituto_mantem_o_nivel_e_nunca_sai_do_gemini():
    assert substituto("Gemini 3.8 Flash (Low)", LISTA) == "Gemini 4 Neon (Low)"
    assert substituto("Gemini 4 Neon (Low)", ["Gemini 4 Neon (High)", "Gemini 4 Carbon (Low)"]) == "Gemini 4 Carbon (Low)"
    assert substituto("Gemini 4 Neon (XHigh)", ["Gemini 4 Carbon (High)", "Gemini 4 Neon (Low)"]) == "Gemini 4 Neon (Low)"
    assert substituto("Gemini 9 (Turbo)", ["Gemini 4 Carbon (High)"]) == "Gemini 4 Carbon (High)"
    assert substituto("Gemini 3.8 Flash (Low)", ["Claude Opus 5.5 (Low)", "Orchestrator (Neon)"]) is None
    assert substituto("Gemini 4 Neon (Low)", ["Gemini 4 Neon (Low)"]) is None


def test_arquivo_vale_mais_que_o_padrao_e_a_escolha_so_vale_da_lista(tmp_path):
    m = Modelos(tmp_path / "m.json", "Gemini 4 Neon (Low)", listar=lambda: list(LISTA))
    assert m.atual() == "Gemini 4 Neon (Low)" and m.trocado() is None
    assert m.escolher("Gemini 4 Carbon (Low)") == "Gemini 4 Carbon (Low)"
    assert Modelos(tmp_path / "m.json", "outro", listar=list).atual() == "Gemini 4 Carbon (Low)"
    with pytest.raises(ValueError):
        m.escolher("Gemini 3.8 Flash (Low)")
    assert m.atual() == "Gemini 4 Carbon (Low)"


def test_arquivo_estragado_volta_ao_padrao(tmp_path):
    (tmp_path / "m.json").write_text("{nao é json")
    assert Modelos(tmp_path / "m.json", "Gemini 4 Neon (Low)").atual() == "Gemini 4 Neon (Low)"


def test_troca_por_falta_grava_e_avisa_e_escolher_apaga_o_aviso(tmp_path):
    m = Modelos(tmp_path / "m.json", "Gemini 3.8 Flash (Low)", listar=lambda: list(LISTA))
    assert m.trocar_por_falta("Gemini 3.8 Flash (Low)", ler_lista(ERRO)) == "Gemini 4 Neon (Low)"
    assert m.atual() == "Gemini 4 Neon (Low)"
    assert m.trocado()["de"] == "Gemini 3.8 Flash (Low)" and m.trocado()["para"] == "Gemini 4 Neon (Low)"
    m.escolher("Gemini 4 Neon (High)")
    assert m.trocado() is None


def test_troca_sem_gemini_nao_grava_nada(tmp_path):
    m = Modelos(tmp_path / "m.json", "Gemini 3.8 Flash (Low)", listar=lambda: ["Claude Opus 5.5 (Low)"])
    assert m.trocar_por_falta("Gemini 3.8 Flash (Low)") is None
    assert not (tmp_path / "m.json").exists()


def test_lista_que_falha_nao_troca(tmp_path):
    def falha():
        raise ErroModelos("agy fora")
    m = Modelos(tmp_path / "m.json", "Gemini 3.8 Flash (Low)", listar=falha)
    assert m.trocar_por_falta("Gemini 3.8 Flash (Low)") is None


def test_varias_leituras_juntas_trocam_uma_vez(tmp_path):
    chamadas = []

    def listar():
        chamadas.append(1)
        return list(LISTA)
    m = Modelos(tmp_path / "m.json", "Gemini 3.8 Flash (Low)", listar=listar)
    novos = []
    fios = [threading.Thread(target=lambda: novos.append(m.trocar_por_falta("Gemini 3.8 Flash (Low)")))
            for _ in range(8)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert set(novos) == {"Gemini 4 Neon (Low)"} and len(chamadas) == 1


@pytest.fixture
def agy_que_some(tmp_path, monkeypatch):
    """agy falso que recusa o 3.8 Flash (com a lista no erro) e responde com qualquer outro."""
    log = tmp_path / "chamadas.log"
    script = tmp_path / "agy"
    script.write_text(f"""#!/bin/sh
echo "$*" >> {log}
case "$*" in
  *"Gemini 3.8 Flash"*) printf '%s' {json.dumps(json.dumps({"status": "ERROR", "response": "", "error": ERRO}))}; exit 1;;
  *) printf '%s' '{{"status": "SUCCESS", "response": "ok", "structured_output": {{}}}}';;
esac
""")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    return log


def test_modelo_sumido_e_trocado_e_a_chamada_refeita(agy_que_some, tmp_path, monkeypatch):
    m = Modelos(tmp_path / "m.json", "Gemini 3.8 Flash (Low)", listar=lambda: pytest.fail("a lista do erro basta"))
    monkeypatch.setattr(agy, "SUBSTITUIR_MODELO", m.trocar_por_falta)
    saida = agy.rodar_agy(["--print", "oi", "--model", "Gemini 3.8 Flash (Low)"], cwd=str(tmp_path), timeout_s=5)
    assert saida["response"] == "ok"
    chamadas = agy_que_some.read_text().splitlines()
    assert len(chamadas) == 2 and "Gemini 4 Neon (Low)" in chamadas[1]
    assert m.atual() == "Gemini 4 Neon (Low)" and m.trocado()["de"] == "Gemini 3.8 Flash (Low)"


def test_sem_substituto_o_erro_diz_onde_escolher(agy_que_some, tmp_path, monkeypatch):
    monkeypatch.setattr(agy, "SUBSTITUIR_MODELO", lambda ruim, lista: None)
    with pytest.raises(agy.ErroAgy, match="Administração › Sistema"):
        agy.rodar_agy(["--print", "oi", "--model", "Gemini 3.8 Flash (Low)"], cwd=str(tmp_path), timeout_s=5)
    assert len(agy_que_some.read_text().splitlines()) == 1


AUTH = {"Authorization": "Bearer segredo-de-teste"}


@pytest.fixture
def cliente_modelos(tmp_path, monkeypatch):
    m = Modelos(tmp_path / "m.json", "Gemini 4 Neon (Low)", listar=lambda: list(LISTA))
    monkeypatch.setattr(api, "MODELOS", m)
    return TestClient(api.app), m


def test_rotas_de_modelo(cliente_modelos):
    cliente, m = cliente_modelos
    assert cliente.get("/modelos").status_code == 401
    r = cliente.get("/modelos", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"atual": "Gemini 4 Neon (Low)", "padrao": "Gemini 4 Neon (Low)", "disponiveis": LISTA,
                        "trocado": None}
    assert cliente.put("/modelo", json={"modelo": "Gemini 9"}, headers=AUTH).status_code == 400
    r = cliente.put("/modelo", json={"modelo": "Gemini 4 Carbon (Low)"}, headers=AUTH)
    assert r.status_code == 200 and r.json() == {"atual": "Gemini 4 Carbon (Low)"}
    assert api.config().modelo == "Gemini 4 Carbon (Low)"


def test_rotas_de_modelo_com_o_agy_fora(tmp_path, monkeypatch):
    def falha():
        raise ErroModelos("agy fora")
    monkeypatch.setattr(api, "MODELOS", Modelos(tmp_path / "m.json", "X", listar=falha))
    cliente = TestClient(api.app)
    assert cliente.get("/modelos", headers=AUTH).status_code == 503
    assert cliente.put("/modelo", json={"modelo": "X"}, headers=AUTH).status_code == 503


def test_padrao_do_codigo_e_o_neon_low():
    assert agy.MODELO_PADRAO == "Gemini 4 Neon (Low)"
