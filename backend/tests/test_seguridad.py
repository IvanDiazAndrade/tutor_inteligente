"""Secreto, vigencia e invalidación de los tokens, borrado de la cuenta y contraseña nueva."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.test_api_auth import APODERADO, _apoderado_con_token, _cabecera, _crear_estudiante
from tests.test_api_auth import _login_estudiante as _entrar
from tests.test_api_ejercicios import _responder, _servir
from tutor import cuentas
from tutor.config import Settings, get_settings
from tutor.main import app
from tutor.modelos import Apoderado, Estudiante, Intento
from tutor.seguridad import crear_token, exigir_secreto_seguro

# Secreto -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "secreto",
    [
        "",
        "a" * 31,
        " " * 40,
        "cambiar-por-un-valor-largo-y-aleatorio",  # el de .env.example hasta el 12-dic-2026
        "solo-para-desarrollo-no-usar-en-produccion-0123456789",  # el valor por defecto de antes
    ],
)
def test_un_secreto_inseguro_no_se_acepta(secreto):
    with pytest.raises(RuntimeError, match="token_urlsafe"):
        exigir_secreto_seguro(Settings(jwt_secret=secreto))


def test_un_secreto_aleatorio_se_acepta():
    exigir_secreto_seguro(Settings(jwt_secret="kX3v9Qw_7bLz2Rf-8sTn4Yc1Hd6Jm0Pg5Ua-EiOoVtB"))


def test_sin_secreto_la_api_no_arranca(monkeypatch):
    monkeypatch.delenv("JWT_SECRET")
    sin_secreto = Settings(_env_file=None)
    assert sin_secreto.jwt_secret.get_secret_value() == ""
    monkeypatch.setattr("tutor.main.get_settings", lambda: sin_secreto)
    with pytest.raises(RuntimeError, match="JWT_SECRET"), TestClient(app):
        pass


# Tokens ------------------------------------------------------------------------------------


def _firmar(carga: dict, secreto: str | None = None) -> str:
    return jwt.encode(
        carga, secreto or get_settings().jwt_secret.get_secret_value(), algorithm="HS256"
    )


def _perfil(cliente, token: str) -> int:
    return cliente.get("/estudiante/perfil", headers=_cabecera(token)).status_code


def test_tokens_que_no_sirven(cliente, estudiante):
    ahora = datetime.now(UTC)
    carga = {"sub": str(estudiante.id), "rol": "estudiante", "exp": ahora + timedelta(hours=1)}

    assert _perfil(cliente, _firmar(carga)) == 200
    assert _perfil(cliente, _firmar(carga | {"exp": ahora - timedelta(seconds=1)})) == 401
    assert _perfil(cliente, _firmar(carga, "otra-clave-0123456789-0123456789-0123")) == 401
    assert _perfil(cliente, _firmar(carga | {"sub": str(uuid.uuid4())})) == 401
    assert _perfil(cliente, _firmar(carga | {"ver": 1})) == 401
    assert _perfil(cliente, _firmar(carga | {"ver": "x"})) == 401


@pytest.mark.parametrize(("rol", "horas"), [("estudiante", 8), ("apoderado", 24)])
def test_vigencia_de_los_tokens(rol, horas):
    carga = jwt.decode(crear_token(uuid.uuid4(), rol), options={"verify_signature": False})
    assert carga["exp"] - carga["iat"] == horas * 3600
    assert set(carga) == {"sub", "rol", "iat", "exp", "ver"}  # ningún dato personal


def test_cambiar_el_pin_cierra_las_sesiones_del_estudiante(cliente):
    apoderado = _apoderado_con_token(cliente)
    estudiante_id = _crear_estudiante(cliente, apoderado)
    token = _entrar(cliente, estudiante_id, "1234").json()["token"]
    ruta = f"/apoderado/estudiantes/{estudiante_id}"

    cliente.patch(ruta, json={"curso": 6}, headers=_cabecera(apoderado))
    assert _perfil(cliente, token) == 200  # solo el PIN las cierra

    cliente.patch(ruta, json={"pin": "9876"}, headers=_cabecera(apoderado))
    assert _perfil(cliente, token) == 401
    assert _perfil(cliente, _entrar(cliente, estudiante_id, "9876").json()["token"]) == 200
    # El apoderado sigue dentro.
    assert cliente.get("/apoderado/estudiantes", headers=_cabecera(apoderado)).status_code == 200


# Borrar la cuenta --------------------------------------------------------------------------


def _borrar_cuenta(cliente, token: str, contrasena: str):
    return cliente.request(
        "DELETE",
        "/apoderado/cuenta",
        json={"contrasena": contrasena},
        headers=_cabecera(token),
    )


def test_borrar_la_cuenta_elimina_todo_lo_suyo(cliente, cabecera, sesion, estudiante):
    servido = _servir(cliente, cabecera)
    _responder(cliente, cabecera, servido["servidoId"], "1")
    assert sesion.scalar(select(func.count()).select_from(Intento)) == 1
    dueno = sesion.get(Apoderado, estudiante.apoderado_id)
    cuentas.restablecer(sesion, dueno.email, "clave-segura-1")
    token = crear_token(dueno.id, "apoderado", dueno.token_version)
    _apoderado_con_token(cliente)  # otra cuenta, que no se toca

    assert _borrar_cuenta(cliente, token, "clave-segura-1").status_code == 204

    assert sesion.scalars(select(Apoderado.email)).all() == [APODERADO["email"]]
    for tabla in (Estudiante, Intento):
        assert sesion.scalar(select(func.count()).select_from(tabla)) == 0
    assert _perfil(cliente, cabecera["Authorization"].removeprefix("Bearer ")) == 401
    assert cliente.get("/apoderado/estudiantes", headers=_cabecera(token)).status_code == 401


def test_con_otra_contrasena_no_se_borra_nada(cliente, sesion):
    token = _apoderado_con_token(cliente)
    _crear_estudiante(cliente, token)

    respuesta = _borrar_cuenta(cliente, token, "no-es-la-clave")

    assert respuesta.status_code == 403
    assert respuesta.json()["detail"] == "La contraseña no es correcta."
    assert sesion.scalar(select(func.count()).select_from(Estudiante)) == 1
    assert (
        cliente.request("DELETE", "/apoderado/cuenta", json={"contrasena": "x"}).status_code == 401
    )


def test_adivinar_la_contrasena_al_borrar_tambien_tiene_limite(cliente):
    token = _apoderado_con_token(cliente)  # el ingreso ya gastó 1 de los 10 intentos
    estados = [_borrar_cuenta(cliente, token, "no-es").status_code for _ in range(10)]
    assert estados == [403] * 9 + [429]


# Contraseña olvidada -------------------------------------------------------------------------


def test_restablecer_la_contrasena_cambia_el_ingreso_y_cierra_las_sesiones(cliente, sesion):
    anterior = _apoderado_con_token(cliente)
    cuentas.restablecer(sesion, "Apoderado@Ejemplo.cl", "clave-nueva-2")

    assert cliente.get("/apoderado/estudiantes", headers=_cabecera(anterior)).status_code == 401
    assert cliente.post("/auth/apoderado/login", json=APODERADO).status_code == 401
    nueva = APODERADO | {"contrasena": "clave-nueva-2"}
    token = cliente.post("/auth/apoderado/login", json=nueva).json()["token"]
    assert cliente.get("/apoderado/estudiantes", headers=_cabecera(token)).status_code == 200


@pytest.mark.parametrize(
    ("correo", "contrasena", "mensaje"),
    [
        ("nadie@ejemplo.cl", "clave-nueva-2", "No hay una cuenta"),
        (APODERADO["email"], "corta", "8"),
        (APODERADO["email"], "ñ" * 40, "72"),
    ],
)
def test_restablecer_rechaza_lo_que_no_corresponde(cliente, sesion, correo, contrasena, mensaje):
    _apoderado_con_token(cliente)
    with pytest.raises(ValueError, match=mensaje):
        cuentas.restablecer(sesion, correo, contrasena)
    assert cliente.post("/auth/apoderado/login", json=APODERADO).status_code == 200


def test_el_comando_pide_la_contrasena_dos_veces_sin_mostrarla(monkeypatch, capsys):
    escritas = iter(["clave-nueva-2", "otra-distinta"])
    monkeypatch.setattr(cuentas.getpass, "getpass", lambda _: next(escritas))
    with pytest.raises(SystemExit) as salida:
        cuentas.main(["restablecer", APODERADO["email"]])
    assert salida.value.code == 1
    assert "no coinciden" in capsys.readouterr().out
