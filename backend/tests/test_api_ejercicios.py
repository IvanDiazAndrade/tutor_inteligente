"""Flujo del ejercicio de punta a punta: F1, F2, F3 y resolvamos juntos."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from tests.conftest import UNIDAD
from tutor.modelos import (
    Apoderado,
    DominioOA,
    Ejercicio,
    EjercicioServido,
    Estudiante,
    Intento,
    Sesion,
    Unidad,
)
from tutor.seguridad import crear_token


def _servir(cliente, cabecera, unidad=UNIDAD):
    respuesta = cliente.post(f"/estudiante/unidades/{unidad}/ejercicio", headers=cabecera)
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()


def _ejercicio(sesion, servido_id: str) -> Ejercicio:
    servido = sesion.get(EjercicioServido, uuid.UUID(servido_id))
    return sesion.get(Ejercicio, servido.ejercicio_id)


def _responder(cliente, cabecera, servido_id, respuesta):
    return cliente.post(
        f"/estudiante/servidos/{servido_id}/respuestas",
        json={"respuesta": respuesta, "tiempoSegundos": 20},
        headers=cabecera,
    )


def _incorrecta(sesion, servido_id: str) -> str:
    return str(int(_ejercicio(sesion, servido_id).respuesta_final) + 500)


def test_servir_no_envia_la_respuesta_ni_la_solucion(cliente, cabecera):
    """RF-D3 / AD-1: la solución de referencia nunca llega al cliente."""
    ejercicio = _servir(cliente, cabecera)

    assert ejercicio["nivel"] == 2  # arranque en frío (modelo_estudiante.md §4)
    assert ejercicio["pistasRestantes"] == 3
    assert ejercicio["formatoRespuesta"] == "numerico"
    assert ejercicio["unidadDescripcion"] == "Dividir con resto"
    prohibidos = {"respuestaFinal", "solucionReferencia", "erroresComunes", "pistas"}
    assert prohibidos.isdisjoint(ejercicio)


def _pedir(cliente, cabecera, unidad=UNIDAD) -> tuple[int, str | None]:
    respuesta = cliente.post(f"/estudiante/unidades/{unidad}/ejercicio", headers=cabecera)
    return respuesta.status_code, respuesta.json().get("detail")


NO_HAY_UNIDAD = (404, "Unidad no encontrada.")
NO_HAY_EJERCICIOS = (404, "Todavía no hay ejercicios para esta unidad.")


def test_una_unidad_sin_banco_no_sirve_nada(cliente, cabecera):
    assert _pedir(cliente, cabecera, "5B-OA7") == NO_HAY_EJERCICIOS
    assert _pedir(cliente, cabecera, "5B-OA99") == NO_HAY_UNIDAD


def test_nunca_sirve_una_unidad_de_un_curso_superior(cliente, cabecera, sesion, estudiante):
    """Con el banco cargado: si la regla se perdiera, habría qué servir."""
    estudiante.curso = 4
    assert _pedir(cliente, cabecera) == NO_HAY_UNIDAD
    estudiante.curso = 6  # las de cursos anteriores sí
    assert _pedir(cliente, cabecera)[0] == 201


def test_nunca_sirve_una_unidad_inactiva(cliente, cabecera, sesion):
    sesion.get(Unidad, UNIDAD).activa = False
    assert _pedir(cliente, cabecera) == NO_HAY_UNIDAD


@pytest.mark.parametrize(
    "cambio",
    [
        {"estado": "retirado"},
        {"estado": "descartado"},
        {"estado": "verificado"},  # espera la revisión humana
        {"estado": "borrador"},
        {"fuente": "gold", "uso_gold": "validacion"},
    ],
)
def test_nunca_sirve_lo_que_no_esta_en_rotacion(cliente, cabecera, sesion, cambio):
    sesion.execute(update(Ejercicio).values(**cambio))
    assert _pedir(cliente, cabecera) == NO_HAY_EJERCICIOS


def test_no_repite_hasta_verlos_todos_y_empieza_por_el_mas_antiguo(cliente, cabecera, sesion):
    """Quedan 5 ejercicios: salen los 5, y después en el mismo orden."""
    _retirar(sesion, 1, 3)
    sobran = sesion.scalars(select(Ejercicio).where(Ejercicio.nivel == 2).offset(5)).all()
    for e in sobran:
        e.estado = "retirado"

    vistos = []
    for minuto in range(10):
        servido_id = uuid.UUID(_servir(cliente, cabecera)["servidoId"])
        servido = sesion.get(EjercicioServido, servido_id)
        vistos.append(servido.ejercicio_id)
        # La prueba ocurre en una sola transacción, con la misma hora para todo: se simula el paso
        # del tiempo.
        servido.servido_en += timedelta(minutes=minuto)

    assert len(set(vistos[:5])) == 5
    assert vistos[5:] == vistos[:5]


def test_respuesta_correcta_da_puntos_y_sube_el_indice(cliente, cabecera, sesion, estudiante):
    servido = _servir(cliente, cabecera)
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final

    respuesta = _responder(cliente, cabecera, servido["servidoId"], correcta).json()

    assert respuesta["resultado"] == "correcta"
    assert respuesta["puntos"] == 20 and "Ganaste 20 puntos" in respuesta["mensaje"]
    sesion.expire_all()
    assert sesion.get(Estudiante, estudiante.id).puntaje_total == 20
    dominio = sesion.get(DominioOA, (estudiante.id, UNIDAD))
    assert dominio.indice == Decimal("0.750") and dominio.intentos_en_unidad == 1
    # Ya resuelto: no acepta otra respuesta.
    assert _responder(cliente, cabecera, servido["servidoId"], correcta).status_code == 409


def test_los_espacios_alrededor_de_la_respuesta_se_ignoran(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final
    respuesta = _responder(cliente, cabecera, servido["servidoId"], f" {correcta} ").json()
    assert respuesta["resultado"] == "correcta"


def test_error_comun_explica_la_causa_sin_revelar(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    ejercicio = _ejercicio(sesion, servido["servidoId"])
    error = ejercicio.errores_comunes[0]

    respuesta = _responder(cliente, cabecera, servido["servidoId"], error["respuesta"]).json()

    assert respuesta["resultado"] == "incorrecta"
    assert error["retroalimentacion"] in respuesta["mensaje"]
    assert ejercicio.respuesta_final not in respuesta["mensaje"].split()
    intento = sesion.query(Intento).one()
    assert intento.patron_error == error["causa"] and not intento.es_correcta


def test_formato_invalido_no_cuenta_como_intento(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    respuesta = _responder(cliente, cabecera, servido["servidoId"], "cuarenta").json()
    assert respuesta["resultado"] == "formato_invalido"
    assert sesion.query(Intento).count() == 0


def test_primer_fallo_en_frio_baja_de_nivel(cliente, cabecera, sesion, estudiante):
    servido = _servir(cliente, cabecera)
    incorrecta = _incorrecta(sesion, servido["servidoId"])
    respuesta = _responder(cliente, cabecera, servido["servidoId"], incorrecta).json()
    assert respuesta["cambioNivel"] == "baja"
    sesion.expire_all()
    assert sesion.get(DominioOA, (estudiante.id, UNIDAD)).nivel_actual == 1


def test_tres_pistas_y_luego_no_hay_mas_con_descuento_de_puntos(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    ruta = f"/estudiante/servidos/{servido['servidoId']}/pistas"
    numeros = [cliente.post(ruta, headers=cabecera).json() for _ in range(2)]
    assert [p["numero"] for p in numeros] == [1, 2]
    assert numeros[1]["pistasRestantes"] == 1
    assert numeros[0]["mensaje"].startswith("Pista 1:")

    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final
    respuesta = _responder(cliente, cabecera, servido["servidoId"], correcta).json()
    assert respuesta["puntos"] == 14  # 20 × 0,70 con dos pistas


def test_no_hay_cuarta_pista(cliente, cabecera):
    servido = _servir(cliente, cabecera)
    ruta = f"/estudiante/servidos/{servido['servidoId']}/pistas"
    for _ in range(3):
        assert cliente.post(ruta, headers=cabecera).status_code == 200
    assert cliente.post(ruta, headers=cabecera).status_code == 409


def test_resolver_juntos_tras_tres_fallos_entrega_pasos_y_un_analogo(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    servido_id = servido["servidoId"]
    ruta = f"/estudiante/servidos/{servido_id}/resolver-juntos"
    assert cliente.post(ruta, headers=cabecera).status_code == 409  # aún no

    incorrecta = _incorrecta(sesion, servido_id)
    for intento in range(3):
        respuesta = _responder(cliente, cabecera, servido_id, incorrecta).json()
        assert respuesta["ofreceResolverJuntos"] == (intento == 2)

    guiada = cliente.post(ruta, headers=cabecera).json()
    original = _ejercicio(sesion, servido_id)
    assert guiada["pasos"] == original.solucion_referencia
    assert guiada["analogo"]["servidoId"] != servido_id
    assert _ejercicio(sesion, guiada["analogo"]["servidoId"]).id != original.id
    sesion.expire_all()
    assert sesion.get(EjercicioServido, uuid.UUID(servido_id)).estado == "explicado"


def test_otro_ejercicio_abandona_el_anterior_sin_penalizar(cliente, cabecera, sesion, estudiante):
    primero = _servir(cliente, cabecera)
    segundo = _servir(cliente, cabecera)

    assert primero["servidoId"] != segundo["servidoId"]
    sesion.expire_all()
    assert sesion.get(EjercicioServido, uuid.UUID(primero["servidoId"])).estado == "abandonado"
    assert sesion.get(DominioOA, (estudiante.id, UNIDAD)).intentos_en_unidad == 0


def test_no_entiendo_no_descuenta_pistas(cliente, cabecera):
    servido = _servir(cliente, cabecera)
    ruta = f"/estudiante/servidos/{servido['servidoId']}/no-entiendo"
    mensaje = cliente.post(ruta, headers=cabecera).json()["mensaje"]
    assert mensaje.startswith("Vamos más despacio.")
    pista = cliente.post(f"/estudiante/servidos/{servido['servidoId']}/pistas", headers=cabecera)
    assert pista.json()["numero"] == 1


def test_no_puede_responder_el_ejercicio_de_otro(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    otro = Estudiante(
        apoderado=Apoderado(email="otro@ejemplo.cl", password_hash="x"),
        alias="Tomás",
        curso=5,
        pin_hash="x",
    )
    sesion.add(otro)
    sesion.commit()
    ajena = {"Authorization": f"Bearer {crear_token(otro.id, 'estudiante')}"}
    assert _responder(cliente, ajena, servido["servidoId"], "1").status_code == 404


def test_comparar_envia_los_valores_y_acepta_el_simbolo(cliente, cabecera, sesion):
    """Comparar y ordenar: la app recibe los valores que muestra, nunca la respuesta."""
    import random

    from tutor.dominio.banco import aprobar_plantilla, registrar_plantillas, reponer_parametricos

    registrar_plantillas(sesion)
    aprobar_plantilla(sesion, "4B-OA8-fracciones", revisor="Pruebas")
    reponer_parametricos(sesion, random.Random(3))
    servido = _servir(cliente, cabecera, "4B-OA8")  # arranque en frío: nivel 2, comparar
    assert servido["formatoRespuesta"] == "comparar"
    assert len(servido["valores"]) == 2
    assert all(v in servido["enunciado"] for v in servido["valores"])
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final
    assert correcta in "<=>" and "respuestaFinal" not in servido
    resultado = _responder(cliente, cabecera, servido["servidoId"], correcta).json()
    assert resultado["resultado"] == "correcta"


def test_ejercicios_numericos_no_envian_valores_ni_casilla_de_entero(cliente, cabecera):
    servido = _servir(cliente, cabecera)
    assert servido["valores"] is None and servido["entradaMixta"] is False


def test_numero_mixto_pide_la_casilla_de_entero_y_se_corrige(cliente, cabecera, sesion, estudiante):
    import random

    from tutor.dominio.banco import aprobar_plantilla, registrar_plantillas, reponer_parametricos

    estudiante.curso = 6
    registrar_plantillas(sesion)
    aprobar_plantilla(sesion, "6B-OA6-mixtos", revisor="Pruebas")
    reponer_parametricos(sesion, random.Random(5))
    servido = _servir(cliente, cabecera, "6B-OA6")
    assert servido["entradaMixta"] is True
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final  # p. ej. "2 1/2"
    resultado = _responder(cliente, cabecera, servido["servidoId"], correcta).json()
    assert resultado["resultado"] == "correcta"


def _retirar(sesion, *niveles: int) -> None:
    sesion.execute(
        update(Ejercicio)
        .where(Ejercicio.unidad_id == UNIDAD, Ejercicio.nivel.in_(niveles))
        .values(estado="retirado")
    )
    sesion.commit()


def test_un_ejercicio_retirado_en_curso_se_puede_terminar(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final
    _retirar(sesion, 1, 2, 3)

    respuesta = _responder(cliente, cabecera, servido["servidoId"], correcta)

    assert respuesta.status_code == 200 and respuesta.json()["resultado"] == "correcta"


def test_sin_stock_en_su_nivel_sirve_el_mas_cercano(cliente, cabecera, sesion, estudiante, caplog):
    _retirar(sesion, 2)

    servido = _servir(cliente, cabecera)

    assert servido["nivel"] == 1  # a igual distancia, el más fácil
    assert _ejercicio(sesion, servido["servidoId"]).nivel == 1
    assert sesion.get(DominioOA, (estudiante.id, UNIDAD)).nivel_actual == 2  # su nivel no cambia
    assert f"{UNIDAD} nivel 2" in caplog.text
    # Los puntos son los del ejercicio que resolvió.
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final
    assert _responder(cliente, cabecera, servido["servidoId"], correcta).json()["puntos"] == 10


def test_si_el_mas_cercano_tampoco_tiene_sigue_buscando(cliente, cabecera, sesion):
    _retirar(sesion, 1, 2)
    assert _servir(cliente, cabecera)["nivel"] == 3


def test_resolver_juntos_ofrece_un_analogo_de_otro_nivel(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    incorrecta = _incorrecta(sesion, servido["servidoId"])
    for _ in range(3):
        _responder(cliente, cabecera, servido["servidoId"], incorrecta)
    _retirar(sesion, 1, 2)  # los fallos lo bajaron al nivel 1

    guiada = cliente.post(
        f"/estudiante/servidos/{servido['servidoId']}/resolver-juntos", headers=cabecera
    ).json()

    assert guiada["analogo"]["nivel"] == 3


def test_unidad_sin_ejercicios_en_ningun_nivel(cliente, cabecera, sesion):
    _retirar(sesion, 1, 2, 3)
    respuesta = cliente.post(f"/estudiante/unidades/{UNIDAD}/ejercicio", headers=cabecera)
    assert respuesta.status_code == 404
    assert respuesta.json()["detail"] == "Todavía no hay ejercicios para esta unidad."


# Registro del intento y sesiones de práctica ----------------------------------------------


def test_responder_guarda_todo_el_intento(cliente, cabecera, sesion, estudiante):
    servido = _servir(cliente, cabecera)
    cliente.post(f"/estudiante/servidos/{servido['servidoId']}/pistas", headers=cabecera)
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final
    respuesta = _responder(cliente, cabecera, servido["servidoId"], correcta).json()
    assert respuesta["puntos"] == 17

    [i] = sesion.query(Intento).all()
    assert (str(i.ejercicio_servido_id), i.estudiante_id) == (servido["servidoId"], estudiante.id)
    assert (i.respuesta, i.es_correcta, i.patron_error) == (correcta, True, None)
    assert (i.pistas_usadas, i.tiempo_segundos, i.puntos) == (1, 20, 17)
    dominio = sesion.get(DominioOA, (estudiante.id, UNIDAD))
    assert (dominio.indice, dominio.racha_correctas) == (Decimal("0.675"), 1)
    assert dominio.fecha_ultimo_intento is not None
    assert sesion.query(Sesion).one().puntaje_obtenido == 17


def _retroceder(sesion, minutos: int) -> None:
    """Como si todo lo anterior hubiera pasado hace `minutos`."""
    delta = timedelta(minutes=minutos)
    for s in sesion.query(Sesion):
        s.inicio -= delta
    for s in sesion.query(EjercicioServido):
        s.servido_en -= delta
        s.terminado_en = s.terminado_en and s.terminado_en - delta
    for i in sesion.query(Intento):
        i.creado_en -= delta
    sesion.commit()


def test_la_sesion_sigue_abierta_mientras_practica(cliente, cabecera, sesion):
    _servir(cliente, cabecera)
    _retroceder(sesion, 29)
    _servir(cliente, cabecera)
    _retroceder(sesion, 29)  # la sesión partió hace 58 minutos, pero nunca paró
    _servir(cliente, cabecera)
    assert sesion.query(Sesion).one().fin is None


def test_tras_media_hora_sin_practicar_empieza_otra_sesion(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    _retroceder(sesion, 10)
    _responder(cliente, cabecera, servido["servidoId"], "0")
    _retroceder(sesion, 31)
    ultima_respuesta = sesion.query(Intento).one().creado_en

    _servir(cliente, cabecera)

    primera, segunda = sesion.query(Sesion).order_by(Sesion.inicio).all()
    assert primera.fin == ultima_respuesta  # no incluye la media hora sin hacer nada
    assert segunda.fin is None


@pytest.mark.parametrize(("enviado", "guardado"), [(90_000, 86_400), (-5, 0), (45, 45)])
def test_un_tiempo_imposible_se_acota_en_vez_de_rechazar_la_respuesta(
    cliente, cabecera, sesion, enviado, guardado
):
    """Un ejercicio abierto desde ayer, o un teléfono con la hora cambiada."""
    servido_id = _servir(cliente, cabecera)["servidoId"]
    respuesta = cliente.post(
        f"/estudiante/servidos/{servido_id}/respuestas",
        json={"respuesta": _incorrecta(sesion, servido_id), "tiempoSegundos": enviado},
        headers=cabecera,
    )
    assert respuesta.status_code == 200
    assert sesion.query(Intento).one().tiempo_segundos == guardado


@pytest.mark.parametrize("enviado", ["x", None, 1.5])
def test_un_tiempo_que_no_es_un_numero_entero_se_rechaza(cliente, cabecera, enviado):
    servido_id = _servir(cliente, cabecera)["servidoId"]
    respuesta = cliente.post(
        f"/estudiante/servidos/{servido_id}/respuestas",
        json={"respuesta": "1", "tiempoSegundos": enviado},
        headers=cabecera,
    )
    assert respuesta.status_code == 422


@pytest.mark.parametrize(
    ("fuente", "formato", "mixta"),
    [("llm", "fraccion", True), ("llm", "numerico", False), ("parametrica", "fraccion", False)],
)
def test_un_problema_de_fracciones_deja_escribir_un_entero_o_un_mixto(
    cliente, cabecera, sesion, fuente, formato, mixta
):
    """ "1/2 + 1/2" puede responderse con 1, y "3/4 + 3/4" con 1 1/2."""
    sesion.execute(
        update(Ejercicio).values(fuente=fuente, formato_respuesta=formato, respuesta_final="1")
    )
    assert _servir(cliente, cabecera)["entradaMixta"] is mixta
