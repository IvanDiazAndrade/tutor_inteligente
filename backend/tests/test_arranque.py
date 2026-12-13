"""El arranque en Render: si falla un paso de startCommand, la API no sube."""

import logging
import os
import shlex
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from tests.conftest import URL_PRUEBAS
from tutor import lecciones, main
from tutor.config import get_settings
from tutor.llm.adaptador import AdaptadorLLM

BACKEND = Path(__file__).resolve().parents[1]
TABLAS = ("unidad", "plantilla", "ejercicio")


def _pasos() -> list[list[str]]:
    """Los comandos de startCommand antes de uvicorn, con el Python de las pruebas."""
    blueprint = yaml.safe_load((BACKEND.parent / "render.yaml").read_text(encoding="utf-8"))
    [servicio] = blueprint["services"]
    *previos, servidor = [shlex.split(x) for x in servicio["startCommand"].split("&&")]
    assert servidor[:2] == ["uvicorn", "tutor.main:app"]
    ejecutables = {"python": [sys.executable], "alembic": [sys.executable, "-m", "alembic"]}
    return [[*ejecutables[programa], *resto] for programa, *resto in previos]


@pytest.fixture
def base_vacia(motor):
    """(URL, conexión) a una base recién creada, sin ninguna tabla."""
    url = make_url(URL_PRUEBAS).set(database="tutor_arranque_test")
    datos = dict(host=url.host, port=url.port, user=url.username, password=url.password)
    borrar = "DROP DATABASE IF EXISTS tutor_arranque_test WITH (FORCE)"
    with psycopg.connect(**datos, dbname="postgres", autocommit=True) as admin:
        admin.execute(borrar)
        admin.execute("CREATE DATABASE tutor_arranque_test")
        try:
            with psycopg.connect(**datos, dbname=url.database, autocommit=True) as conexion:
                yield url.render_as_string(hide_password=False), conexion
        finally:
            admin.execute(borrar)


def test_los_pasos_del_arranque_funcionan_y_se_pueden_repetir(base_vacia):
    url, conexion = base_vacia
    entorno = {**os.environ, "DATABASE_URL": url, "PYTHONDONTWRITEBYTECODE": "1"}

    def arrancar() -> list[int]:
        for paso in _pasos():
            r = subprocess.run(
                paso, cwd=BACKEND, env=entorno, capture_output=True, text=True, timeout=60
            )
            assert r.returncode == 0, f"{paso}\n{r.stdout}\n{r.stderr}"
        return [conexion.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLAS]

    primera = arrancar()
    assert all(primera)
    assert arrancar() == primera


def test_la_api_arranca_y_se_cierra(motor):
    with TestClient(main.app) as cliente:
        assert cliente.get("/listo").status_code == 200


def test_avisa_si_falta_la_clave_del_llm(caplog):
    with TestClient(main.app):
        pass
    assert "OPENAI_API_KEY" in caplog.text


def test_avisa_si_un_prompt_esta_malo_y_arranca_igual(caplog, monkeypatch, tmp_path):
    """El tutor funciona con sus mensajes locales, así que no es motivo para no arrancar."""
    rotos = get_settings().model_copy(update={"prompts_dir": str(tmp_path)})
    monkeypatch.setattr(main, "get_adaptador", lambda: AdaptadorLLM(None, rotos))
    with TestClient(main.app):
        pass
    errores = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert errores and "pista" in caplog.text


def test_con_un_archivo_de_lecciones_invalido_no_arranca(monkeypatch, tmp_path):
    """Antes se descubría cuando el primer niño abría una lección."""
    malo = tmp_path / "lecciones.yaml"
    malo.write_text("lecciones: [{unidad_id: 5B-OA4}]", encoding="utf-8")
    monkeypatch.setattr(main, "lecciones", lambda: lecciones.leer_lecciones(malo))
    with pytest.raises(ValueError), TestClient(main.app):
        pass
