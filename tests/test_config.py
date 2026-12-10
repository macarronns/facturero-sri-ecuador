import os

from facturacion.config import cargar_env


def test_cargar_env(tmp_path, monkeypatch):
    for k in ("FE_A", "FE_B", "FE_C", "FE_D"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("FE_D", "ya-estaba")
    env = tmp_path / ".env"
    env.write_text('# comentario\nFE_A=PÉREZ LÓPEZ MARÍA JOSÉ\nFE_B="con comillas"\nexport FE_C=x=y\nFE_D=nuevo\n', encoding="utf-8")
    cargar_env(env)
    assert os.environ["FE_A"] == "PÉREZ LÓPEZ MARÍA JOSÉ"
    assert os.environ["FE_B"] == "con comillas"
    assert os.environ["FE_C"] == "x=y"
    assert os.environ["FE_D"] == "ya-estaba"
