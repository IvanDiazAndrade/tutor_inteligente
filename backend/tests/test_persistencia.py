"""Lo que la API responde como guardado queda de verdad en la base de datos.

Se lee con otra sesión y otra conexión: un cambio sin commit no se ve desde ahí.
"""

from sqlalchemy import func, select

from tests.test_api_auth import _apoderado_con_token, _cabecera, _crear_estudiante
from tutor.db import get_session
from tutor.main import app
from tutor.modelos import Apoderado, Estudiante


def test_el_registro_queda_guardado(api_real):
    cliente, fabrica = api_real
    datos = {"email": "g@ejemplo.cl", "contrasena": "clave-segura-1"}
    assert cliente.post("/auth/apoderado/registro", json=datos).status_code == 201

    with fabrica() as otra:
        assert otra.scalar(select(func.count()).select_from(Apoderado)) == 1


def test_editar_el_perfil_queda_guardado(api_real):
    cliente, fabrica = api_real
    token = _apoderado_con_token(cliente)
    estudiante_id = _crear_estudiante(cliente, token)
    respuesta = cliente.patch(
        f"/apoderado/estudiantes/{estudiante_id}", json={"curso": 6}, headers=_cabecera(token)
    )
    assert respuesta.status_code == 200

    with fabrica() as otra:
        assert otra.scalar(select(Estudiante.curso)) == 6


def test_cada_peticion_usa_su_propia_sesion_como_en_produccion(cliente):
    """Con una sesión compartida, una petición vería lo que la anterior no guardó."""
    abrir = app.dependency_overrides[get_session]
    primera, segunda = abrir(), abrir()
    una, otra = next(primera), next(segunda)
    try:
        assert una is not otra
        assert una.autoflush is False  # igual que tutor.db.SessionLocal
    finally:
        segunda.close()
        primera.close()
