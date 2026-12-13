"""Límites de intentos y cuota diaria del LLM."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.test_api_auth import APODERADO, _apoderado_con_token
from tests.test_api_ejercicios import _incorrecta, _responder, _servir
from tests.test_llm import _adaptador
from tutor import limites
from tutor.config import get_settings
from tutor.limites import LimiteVentana
from tutor.llm.adaptador import get_adaptador
from tutor.llm.proveedores import ProveedorSimulado
from tutor.main import app
from tutor.modelos import Estudiante, LlamadaLLM, Sesion

AVISO = "Demasiados intentos. Espera unos minutos."


def _ingresar(cliente, correo=APODERADO["email"], **cabeceras):
    cuerpo = {"email": correo, "contrasena": "no-es-la-clave"}
    return cliente.post("/auth/apoderado/login", json=cuerpo, headers=cabeceras)


def test_la_ventana_se_desliza():
    ahora = [0.0]
    limite = LimiteVentana(2, 60, lambda: ahora[0])
    assert [limite.permite("a") for _ in range(3)] == [True, True, False]
    assert limite.permite("b")  # cada clave lleva su cuenta
    ahora[0] = 59
    assert not limite.permite("a")  # lo rechazado no alarga la espera
    ahora[0] = 60
    assert [limite.permite("a") for _ in range(3)] == [True, True, False]


def test_la_ventana_no_guarda_claves_vencidas():
    ahora = [0.0]
    limite = LimiteVentana(2, 60, lambda: ahora[0])
    for n in range(LimiteVentana.CLAVES_ANTES_DE_LIMPIAR):
        limite.permite(str(n))
    ahora[0] = 61
    limite.permite("nueva")
    assert len(limite) == 1


def test_el_intento_once_con_el_mismo_correo_se_rechaza(cliente):
    _apoderado_con_token(cliente)  # 1 intento, correcto
    assert [_ingresar(cliente).status_code for _ in range(9)] == [401] * 9
    # Ni cambiando mayúsculas ni con la contraseña correcta.
    respuesta = _ingresar(cliente, "APODERADO@ejemplo.cl")
    assert respuesta.status_code == 429 and respuesta.json()["detail"] == AVISO
    assert cliente.post("/auth/apoderado/login", json=APODERADO).status_code == 429
    assert _ingresar(cliente, "otra@ejemplo.cl").status_code == 401


def test_muchos_correos_desde_una_conexion_tambien_tienen_limite(cliente):
    estados = [_ingresar(cliente, f"c{n}@ejemplo.cl").status_code for n in range(31)]
    assert estados == [401] * 30 + [429]


def test_cinco_registros_por_hora_y_conexion(cliente):
    def registrar(n):
        cuenta = {"email": f"c{n}@ejemplo.cl", "contrasena": "clave-segura-1"}
        return cliente.post("/auth/apoderado/registro", json=cuenta).status_code

    assert [registrar(n) for n in range(6)] == [201] * 5 + [429]


# Detrás de un proxy (Render) -------------------------------------------------------------------


@pytest.fixture
def tras_proxy(monkeypatch):
    ajustes = get_settings().model_copy(update={"ip_cabecera": "CF-Connecting-IP"})
    monkeypatch.setattr(limites, "get_settings", lambda: ajustes)


def test_tras_un_proxy_cada_cliente_lleva_su_cuenta(cliente, tras_proxy):
    for n in range(30):
        _ingresar(cliente, f"c{n}@ejemplo.cl", **{"CF-Connecting-IP": "203.0.113.1"})
    # X-Forwarded-For la escribe el cliente: cambiarla no sirve para eludir el límite.
    misma = {"CF-Connecting-IP": "203.0.113.1", "X-Forwarded-For": "198.51.100.9"}
    assert _ingresar(cliente, "x@ejemplo.cl", **misma).status_code == 429
    otra = {"CF-Connecting-IP": "203.0.113.2"}
    assert _ingresar(cliente, "x@ejemplo.cl", **otra).status_code == 401


def test_si_el_proxy_no_informa_la_direccion_no_se_bloquea_a_todos(cliente, tras_proxy, caplog):
    estados = {_ingresar(cliente, f"c{n}@ejemplo.cl").status_code for n in range(35)}
    assert estados == {401}
    assert caplog.text.count("CF-Connecting-IP") == 1  # avisa una vez, sin llenar el registro
    # El límite por correo no depende de la dirección.
    assert [_ingresar(cliente).status_code for _ in range(11)][-1] == 429


# Cuota diaria del LLM por estudiante -------------------------------------------------------------


@pytest.fixture
def llm(cliente) -> ProveedorSimulado:
    proveedor = ProveedorSimulado(funcion=lambda _: "Piensa en grupos iguales.")
    adaptador = _adaptador(proveedor)
    app.dependency_overrides[get_adaptador] = lambda: adaptador
    return proveedor


def _llamadas_previas(sesion, estudiante, cantidad: int, cuando=None, **cambios):
    practica = sesion.query(Sesion).filter_by(estudiante_id=estudiante.id).first()
    datos = dict(
        operacion="generarPista",
        modelo="m",
        version_prompt="v",
        resultado="ok",
        tokens_entrada=10,
        sesion_id=practica.id,
        creado_en=cuando or datetime.now(UTC),
    )
    sesion.add_all(LlamadaLLM(**(datos | cambios)) for _ in range(cantidad))
    sesion.commit()


def _no_entiendo(cliente, cabecera, servido_id):
    return cliente.post(f"/estudiante/servidos/{servido_id}/no-entiendo", headers=cabecera)


def test_al_llegar_a_la_cuota_del_dia_se_usan_mensajes_locales(
    cliente, cabecera, sesion, estudiante, llm
):
    servido_id = _servir(cliente, cabecera)["servidoId"]
    _llamadas_previas(sesion, estudiante, 59)

    assert _no_entiendo(cliente, cabecera, servido_id).status_code == 200  # la número 60
    assert len(llm.solicitudes) == 1

    respuesta = _no_entiendo(cliente, cabecera, servido_id)
    assert respuesta.status_code == 200
    assert respuesta.json()["mensaje"].startswith("Vamos más despacio.")
    pista = cliente.post(f"/estudiante/servidos/{servido_id}/pistas", headers=cabecera)
    assert pista.status_code == 200
    incorrecta = _incorrecta(sesion, servido_id)
    for _ in range(3):
        assert _responder(cliente, cabecera, servido_id, incorrecta).json()["degradado"] is True
    guiada = cliente.post(f"/estudiante/servidos/{servido_id}/resolver-juntos", headers=cabecera)
    assert guiada.status_code == 200 and guiada.json()["pasos"]
    assert len(llm.solicitudes) == 1


def test_lo_que_no_cuenta_para_la_cuota(cliente, cabecera, sesion, estudiante, llm):
    servido_id = _servir(cliente, cabecera)["servidoId"]
    medianoche = datetime.now(ZoneInfo("America/Santiago")).replace(hour=0, minute=0, second=0)
    _llamadas_previas(sesion, estudiante, 60, medianoche - timedelta(seconds=1))  # ayer
    _llamadas_previas(
        sesion, estudiante, 60, resultado="timeout", tokens_entrada=0
    )  # sin respuesta
    hermano = Estudiante(apoderado_id=estudiante.apoderado_id, alias="Tomás", curso=4, pin_hash="x")
    sesion.add(hermano)
    sesion.flush()
    sesion.add(Sesion(estudiante_id=hermano.id))
    sesion.flush()
    _llamadas_previas(sesion, hermano, 60)

    _no_entiendo(cliente, cabecera, servido_id)
    assert len(llm.solicitudes) == 1
