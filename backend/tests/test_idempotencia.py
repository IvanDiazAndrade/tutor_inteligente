"""Reintentos seguros: la misma `Idempotency-Key` recibe la misma respuesta, sin repetir efectos.

Pasa cuando la app se rinde o pierde la conexión antes de ver la respuesta, pero el servidor sí
la procesó: al reintentar, el niño no debe perder otra pista ni sumar otro error.
"""

import pytest

from tests.test_api_ejercicios import _ejercicio, _incorrecta, _servir
from tests.test_concurrencia import PETICIONES, Practica, _a_la_vez
from tests.test_llm import con_llm  # noqa: F401  (fixture)
from tutor.llm.adaptador import PasosNarrados
from tutor.modelos import EjercicioServido, Intento, RespuestaGuardada

CLAVE = "clave-de-prueba-1"


def _pedir(cliente, cabecera, servido_id, operacion, clave=None, cuerpo=None):
    cabeceras = {**cabecera, **({"Idempotency-Key": clave} if clave else {})}
    return cliente.post(
        f"/estudiante/servidos/{servido_id}/{operacion}", json=cuerpo, headers=cabeceras
    )


def _responder(cliente, cabecera, servido_id, respuesta, clave=None):
    cuerpo = {"respuesta": respuesta, "tiempoSegundos": 5}
    return _pedir(cliente, cabecera, servido_id, "respuestas", clave, cuerpo)


@pytest.fixture
def servido_id(cliente, cabecera) -> str:
    return _servir(cliente, cabecera)["servidoId"]


def test_reintentar_una_respuesta_no_la_cuenta_dos_veces(cliente, cabecera, sesion, servido_id):
    incorrecta = _incorrecta(sesion, servido_id)
    primera = _responder(cliente, cabecera, servido_id, incorrecta, CLAVE)
    segunda = _responder(cliente, cabecera, servido_id, incorrecta, CLAVE)

    assert primera.status_code == segunda.status_code == 200
    assert segunda.json() == primera.json()
    assert sesion.query(Intento).count() == 1


def test_reintentar_la_respuesta_correcta_devuelve_el_logro(cliente, cabecera, sesion, servido_id):
    """El ejercicio ya terminó, pero el reintento debe mostrar los puntos y no un error."""
    correcta = _ejercicio(sesion, servido_id).respuesta_final
    primera = _responder(cliente, cabecera, servido_id, correcta, CLAVE)
    segunda = _responder(cliente, cabecera, servido_id, correcta, CLAVE)

    assert segunda.status_code == 200 and segunda.json() == primera.json()
    assert segunda.json()["resultado"] == "correcta"
    # Otra petición distinta sí recibe el aviso de que terminó.
    assert _responder(cliente, cabecera, servido_id, correcta, "otra-clave").status_code == 409


def test_reintentar_una_pista_descuenta_una_sola(cliente, cabecera, sesion, servido_id):
    primera = _pedir(cliente, cabecera, servido_id, "pistas", CLAVE)
    segunda = _pedir(cliente, cabecera, servido_id, "pistas", CLAVE)
    assert segunda.json() == primera.json() and primera.json()["numero"] == 1
    assert sesion.query(EjercicioServido).one().pistas_usadas == 1


def test_reintentar_resolver_juntos_devuelve_el_mismo_analogo(
    cliente, cabecera, sesion, servido_id
):
    for _ in range(3):
        _responder(cliente, cabecera, servido_id, _incorrecta(sesion, servido_id))
    primera = _pedir(cliente, cabecera, servido_id, "resolver-juntos", CLAVE)
    segunda = _pedir(cliente, cabecera, servido_id, "resolver-juntos", CLAVE)
    assert segunda.status_code == 200 and segunda.json() == primera.json()
    assert segunda.json()["analogo"]["servidoId"]
    assert sesion.query(EjercicioServido).count() == 2


def test_claves_distintas_o_sin_clave_son_intentos_distintos(cliente, cabecera, sesion, servido_id):
    incorrecta = _incorrecta(sesion, servido_id)
    for clave in ("clave-numero-1", "clave-numero-2", None, None):
        assert _responder(cliente, cabecera, servido_id, incorrecta, clave).status_code == 200
    assert sesion.query(Intento).count() == 4
    assert sesion.query(RespuestaGuardada).count() == 2


def test_la_misma_clave_en_otra_operacion_no_se_confunde(cliente, cabecera, sesion, servido_id):
    _responder(cliente, cabecera, servido_id, _incorrecta(sesion, servido_id), CLAVE)
    assert _pedir(cliente, cabecera, servido_id, "pistas", CLAVE).json()["numero"] == 1


def test_una_clave_mal_formada_se_rechaza(cliente, cabecera, servido_id):
    assert _pedir(cliente, cabecera, servido_id, "pistas", "corta").status_code == 422


def test_el_reintento_recibe_el_texto_del_llm_y_no_lo_vuelve_a_llamar(
    cliente,
    cabecera,
    servido_id,
    con_llm,  # noqa: F811
):
    proveedor = con_llm("{nombre}, piensa en armar grupos iguales.")
    primera = _pedir(cliente, cabecera, servido_id, "pistas", CLAVE).json()
    segunda = _pedir(cliente, cabecera, servido_id, "pistas", CLAVE).json()
    assert "Vale, piensa en armar grupos iguales." in primera["mensaje"]
    assert segunda == primera
    assert len(proveedor.solicitudes) == 1


def test_el_reintento_conserva_lo_que_escribio_el_llm(
    cliente,
    cabecera,
    sesion,
    servido_id,
    con_llm,  # noqa: F811
):
    """También al responder y en "Resolvamos juntos", no solo en las pistas."""
    incorrecta = _incorrecta(sesion, servido_id)
    for _ in range(2):
        _responder(cliente, cabecera, servido_id, incorrecta)
    pasos = [f"Mira, {{nombre}}. {p}" for p in _ejercicio(sesion, servido_id).solucion_referencia]
    con_llm("Casi, {nombre}. Revisa los grupos.", PasosNarrados(pasos=pasos))

    for _ in range(2):  # la petición y su reintento
        respuesta = _responder(cliente, cabecera, servido_id, incorrecta, CLAVE).json()
        assert respuesta["mensaje"] == "Casi, Vale. Revisa los grupos."
        assert respuesta["degradado"] is False
    for _ in range(2):
        guiada = _pedir(cliente, cabecera, servido_id, "resolver-juntos", CLAVE).json()
        assert guiada["pasos"][0].startswith("Mira, Vale.")


def test_un_reintento_durante_la_llamada_recibe_el_mensaje_local(
    cliente,
    cabecera,
    sesion,
    servido_id,
    con_llm,  # noqa: F811
):
    """La app se rindió mientras el LLM escribía: no espera ni recibe un error."""
    durante = []

    def lento(_solicitud):
        durante.append(_pedir(cliente, cabecera, servido_id, "pistas", CLAVE))
        return "Piensa en armar grupos iguales."

    con_llm(funcion=lento)
    _pedir(cliente, cabecera, servido_id, "pistas", CLAVE)

    [reintento] = durante
    assert reintento.status_code == 200 and reintento.json()["numero"] == 1
    assert reintento.json()["mensaje"].startswith("Pista 1: ")


def test_reintentos_simultaneos_con_la_misma_clave(api_real):
    practica = Practica(*api_real)
    practica.cabecera["Idempotency-Key"] = CLAVE
    respuestas = _a_la_vez(lambda: practica.responder(practica.correcta), PETICIONES)
    assert {r.status_code for r in respuestas} == {200}
    assert len({r.text for r in respuestas}) == 1
    with practica.fabrica() as bd:
        assert bd.query(Intento).count() == 1
