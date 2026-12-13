"""Estado del servicio: /salud (Render) y /listo (monitoreo)."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.exc import OperationalError

from tutor import main
from tutor.config import get_settings
from tutor.modelos import PasadaReposicion

cliente = TestClient(main.app)


@pytest.fixture
def sin_base(monkeypatch):
    class MotorCaido:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("caída"))

    monkeypatch.setattr(main, "engine", MotorCaido())


def test_con_la_base_caida_salud_responde_y_listo_no(sin_base):
    """/salud sigue en 200: Render reiniciaría el servicio, y eso no arregla la base."""
    salud = cliente.get("/salud")
    assert salud.status_code == 200
    assert salud.json()["estado"] == "ok" and salud.json()["base_datos"] == "sin conexión"
    assert salud.json()["ultima_reposicion"] is None

    listo = cliente.get("/listo")
    assert listo.status_code == 503 and listo.json() == {"listo": False}


def test_con_la_base_arriba(motor):
    assert cliente.get("/salud").json()["base_datos"] == "ok"
    listo = cliente.get("/listo")
    assert listo.status_code == 200 and listo.json() == {"listo": True}


def test_salud_dice_si_hay_clave_del_llm_sin_mostrarla(motor, monkeypatch):
    assert cliente.get("/salud").json()["llm"] == "sin clave"
    con_clave = get_settings().model_copy(update={"openai_api_key": SecretStr("sk-secreta")})
    monkeypatch.setattr(main, "get_settings", lambda: con_clave)
    respuesta = cliente.get("/salud")
    assert respuesta.json()["llm"] == "activo" and "secreta" not in respuesta.text


def test_salud_informa_la_ultima_reposicion_que_termino_bien(api_real):
    _, fabrica = api_real
    assert cliente.get("/salud").json()["ultima_reposicion"] is None
    with fabrica() as sesion:
        for hora, error in ((8, None), (9, None), (10, "falló")):
            momento = datetime(2026, 12, 13, hora, tzinfo=UTC)
            sesion.add(PasadaReposicion(inicio=momento, fin=momento, error=error))
        sesion.add(PasadaReposicion(inicio=datetime(2026, 12, 13, 11, tzinfo=UTC)))  # en curso
        sesion.commit()
    ultima = cliente.get("/salud").json()["ultima_reposicion"]
    assert datetime.fromisoformat(ultima) == datetime(2026, 12, 13, 9, tzinfo=UTC)
