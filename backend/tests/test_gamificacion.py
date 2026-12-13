"""Gamificación (tarea 64; RF-G1–G4; CU-5, CU-6): puntos, marca personal, estrellas e insignias."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from tests.conftest import UNIDAD
from tests.test_api_ejercicios import _ejercicio, _responder, _servir
from tutor.gamificacion import mensaje, progreso, puntos_por
from tutor.modelos import DominioOA, Estudiante, Intento
from tutor.seguridad import crear_token


def _resolver(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final
    return _responder(cliente, cabecera, servido["servidoId"], correcta).json()


@pytest.mark.parametrize(
    ("nivel", "pistas", "puntos"),
    [
        (1, 0, 10),
        (2, 0, 20),
        (3, 0, 30),
        (2, 1, 17),
        (3, 2, 21),
        # Los medios puntos van hacia arriba: 8,5 · 25,5 · 5,5 · 16,5.
        (1, 1, 9),
        (3, 1, 26),
        (1, 3, 6),
        (3, 3, 17),
    ],  # fmt: skip
)
def test_puntos_ponderados_por_nivel_con_descuento_por_pista(nivel, pistas, puntos):
    assert puntos_por(nivel, pistas) == puntos


def test_con_ayuda_tambien_se_gana_algo():
    assert all(puntos_por(n, 3) > 0 for n in (1, 2, 3))  # RF-P5: el error no se castiga


@pytest.mark.parametrize(
    ("semana", "marca", "esperado"),
    [
        (0, 0, "Empieza cuando quieras"),
        (0, 50, "semana nueva"),
        (60, 50, "Superaste tu marca"),
        (40, 50, "Con 11 puntos más superas tu mejor semana"),
        (30, 0, "primera insignia"),
    ],
)
def test_el_mensaje_compara_solo_contigo_mismo(semana, marca, esperado):
    texto = mensaje(semana, marca, insignias=0)
    assert esperado in texto
    # RF-G3/G4: nada de comparación con otros.
    assert not any(p in texto.lower() for p in ("ranking", "compañeros", "otros", "lugar"))


def test_progreso_sin_practica(cliente, cabecera):
    logros = cliente.get("/estudiante/progreso", headers=cabecera).json()
    assert logros["puntosTotal"] == 0 and logros["puntosSemana"] == 0
    assert logros["unidades"] == [] and logros["insignias"] == 0


def test_progreso_suma_los_puntos_de_la_semana(cliente, cabecera, sesion):
    _resolver(cliente, cabecera, sesion)

    logros = cliente.get("/estudiante/progreso", headers=cabecera).json()
    assert logros["puntosTotal"] == 20 and logros["puntosSemana"] == 20
    assert logros["ejerciciosResueltos"] == 1
    [unidad] = logros["unidades"]
    assert unidad["id"] == UNIDAD and unidad["estrellas"] == 2 and not unidad["insignia"]


def test_la_marca_es_la_mejor_semana_anterior(cliente, cabecera, sesion, estudiante):
    _resolver(cliente, cabecera, sesion)
    intento = sesion.query(Intento).filter_by(estudiante_id=estudiante.id).one()
    intento.creado_en = datetime.now(UTC) - timedelta(days=14)  # fue hace dos semanas
    sesion.commit()

    logros = cliente.get("/estudiante/progreso", headers=cabecera).json()
    assert logros["puntosSemana"] == 0 and logros["mejorSemanaAnterior"] == 20
    assert "semana nueva" in logros["mensaje"]


def test_dominar_la_unidad_entrega_la_insignia_una_sola_vez(cliente, cabecera, sesion, estudiante):
    sesion.add(
        DominioOA(
            estudiante_id=estudiante.id,
            unidad_id=UNIDAD,
            indice=Decimal("0.75"),
            nivel_actual=2,
            racha_correctas=0,
            intentos_en_unidad=5,
        )
    )
    sesion.commit()

    respuesta = _resolver(cliente, cabecera, sesion)
    assert respuesta["insignia"] == "Dividir con resto"
    assert "insignia" in respuesta["mensaje"]

    logros = cliente.get("/estudiante/progreso", headers=cabecera).json()
    assert logros["insignias"] == 1 and logros["unidades"][0]["estrellas"] == 3

    # Ya dominada: la siguiente correcta no vuelve a anunciarla.
    assert _resolver(cliente, cabecera, sesion)["insignia"] is None


def test_dos_aciertos_no_bastan_para_la_insignia(cliente, cabecera, sesion):
    """Con α = 0,5 en los primeros intentos, dos aciertos dejan el índice en 0,875."""
    insignias = [_resolver(cliente, cabecera, sesion)["insignia"] for _ in range(5)]
    assert insignias == [None] * 4 + ["Dividir con resto"]

    [unidad] = cliente.get("/estudiante/progreso", headers=cabecera).json()["unidades"]
    assert unidad["estrellas"] == 3 and unidad["insignia"]


def test_los_logros_de_un_hermano_no_son_mios(cliente, cabecera, sesion, estudiante):
    hermano = Estudiante(apoderado_id=estudiante.apoderado_id, alias="Teo", curso=5, pin_hash="x")
    sesion.add(hermano)
    sesion.commit()
    antes = cliente.get("/estudiante/progreso", headers=cabecera).json()
    suya = {"Authorization": f"Bearer {crear_token(hermano.id, 'estudiante')}"}
    _resolver(cliente, suya, sesion)

    assert cliente.get("/estudiante/progreso", headers=cabecera).json() == antes
    assert cliente.get("/estudiante/progreso", headers=suya).json()["ejerciciosResueltos"] == 1


def test_un_intento_del_domingo_en_la_noche_cuenta_en_esa_semana(
    cliente, cabecera, sesion, estudiante
):
    """Domingo 27-sep a las 23:00 en Chile ya es lunes en UTC."""
    _resolver(cliente, cabecera, sesion)
    sesion.query(Intento).one().creado_en = datetime(2026, 9, 28, 2, tzinfo=UTC)
    sesion.commit()
    domingo = progreso(sesion, estudiante, datetime(2026, 9, 28, 2, 30, tzinfo=UTC))
    assert (domingo.puntos_semana, domingo.mejor_semana_anterior) == (20, 0)
    lunes = progreso(sesion, estudiante, datetime(2026, 9, 28, 12, tzinfo=UTC))
    assert (lunes.puntos_semana, lunes.mejor_semana_anterior) == (0, 20)
