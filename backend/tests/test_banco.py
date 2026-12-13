"""Banco de ejercicios paramétricos: registro, aprobación única y reposición de celdas."""

import random
from contextlib import nullcontext

import pytest
from sqlalchemy import select

from tutor.catalogo import RUTA_POR_DEFECTO, cargar_catalogo, leer_catalogo
from tutor.dominio.banco import (
    STOCK_OBJETIVO,
    aprobar_plantilla,
    main,
    pendientes_de_aprobacion,
    registrar_plantillas,
    reponer_parametricos,
    stock_por_celda,
)
from tutor.dominio.plantillas import PLANTILLAS
from tutor.dominio.plantillas.base import huella
from tutor.modelos import Ejercicio, Plantilla


@pytest.fixture
def banco(sesion):
    cargar_catalogo(sesion, leer_catalogo(RUTA_POR_DEFECTO))
    registrar_plantillas(sesion)
    return sesion


def test_sin_aprobar_no_se_genera_nada(banco):
    assert reponer_parametricos(banco, random.Random(1)) == {}
    assert stock_por_celda(banco) == {}


def test_una_plantilla_aprobada_llena_sus_tres_celdas(banco):
    aprobar_plantilla(banco, "5B-OA4-div-resto", revisor="Equipo")

    agregados = reponer_parametricos(banco, random.Random(1))

    esperado = {("5B-OA4", n): STOCK_OBJETIVO for n in (1, 2, 3)}
    assert agregados == esperado
    assert stock_por_celda(banco) == esperado
    ejercicio = banco.scalars(select(Ejercicio)).first()
    assert ejercicio.fuente == "parametrica" and ejercicio.estado == "activo"
    assert ejercicio.plantilla_id == "5B-OA4-div-resto" and len(ejercicio.pistas) == 3


def test_reponer_solo_completa_lo_que_falta_y_sin_repetir(banco):
    aprobar_plantilla(banco, "4B-OA9-suma-igual-den", revisor="Equipo")
    reponer_parametricos(banco, random.Random(2))

    assert reponer_parametricos(banco, random.Random(3)) == {}  # nada nuevo que agregar
    for nivel in (1, 2, 3):
        celda = banco.scalars(
            select(Ejercicio).where(Ejercicio.unidad_id == "4B-OA9", Ejercicio.nivel == nivel)
        ).all()
        # La misma suma con y sin figura cuenta como dos ejercicios (ver huella).
        distintos = {huella(e.enunciado, e.representacion, e.regla_validacion) for e in celda}
        assert len(distintos) == len(celda) <= STOCK_OBJETIVO


def test_el_objetivo_es_de_20_ejercicios_por_celda():
    assert STOCK_OBJETIVO == 20


def test_los_problemas_verbales_no_ocupan_el_lugar_de_los_parametricos(banco):
    aprobar_plantilla(banco, "5B-OA4-div-resto", revisor="Equipo")
    for n in range(2):
        banco.add(
            Ejercicio(
                unidad_id="5B-OA4",
                nivel=1,
                fuente="llm",
                estado="activo",
                enunciado=f"Problema verbal {n}",
                formato_respuesta="numerico",
                respuesta_final="5",
                solucion_referencia=["10 : 2 = 5"],
                pistas=["a", "b", "c"],
            )
        )
    banco.commit()

    assert reponer_parametricos(banco, random.Random(1))[("5B-OA4", 1)] == 20
    assert stock_por_celda(banco)[("5B-OA4", 1)] == 22
    assert reponer_parametricos(banco, random.Random(2)) == {}


def test_una_celda_con_pocos_ejercicios_posibles_no_se_rellena_con_repetidos(banco):
    """Límite del diseño (§4.2): en el nivel 1 de 4B-OA9 (denominador ≤ 4 y resultado propio)
    solo existen 4 ejercicios distintos, menos que el stock objetivo."""
    aprobar_plantilla(banco, "4B-OA9-suma-igual-den", revisor="Equipo")
    reponer_parametricos(banco, random.Random(4))

    assert stock_por_celda(banco)[("4B-OA9", 1)] == 4


def test_cambiar_la_version_obliga_a_aprobar_de_nuevo(banco):
    aprobar_plantilla(banco, "5B-OA4-div-resto", revisor="Equipo")
    banco.get(Plantilla, "5B-OA4-div-resto").version = 0  # simula que el código avanzó de versión
    banco.commit()

    registrar_plantillas(banco)

    fila = banco.get(Plantilla, "5B-OA4-div-resto")
    banco.refresh(fila)
    assert fila.version == PLANTILLAS["5B-OA4-div-resto"].version and not fila.aprobada


def _con_version_nueva(banco, plantilla_id: str) -> None:
    """Plantilla aprobada y con ejercicios, cuyo código avanzó de versión."""
    aprobar_plantilla(banco, plantilla_id, revisor="Equipo")
    reponer_parametricos(banco, random.Random(1))
    banco.get(Plantilla, plantilla_id).version = 0
    banco.commit()
    registrar_plantillas(banco)


def test_aprobar_una_version_nueva_retira_los_ejercicios_antiguos(banco):
    _con_version_nueva(banco, "5B-OA4-div-resto")
    assert "5B-OA4-div-resto" in pendientes_de_aprobacion(banco)
    # Siguen disponibles hasta que se apruebe: la unidad no queda vacía tras desplegar.
    assert stock_por_celda(banco)[("5B-OA4", 1)] == STOCK_OBJETIVO

    assert aprobar_plantilla(banco, "5B-OA4-div-resto", revisor="Equipo") == 3 * STOCK_OBJETIVO

    assert stock_por_celda(banco) == {}
    assert "5B-OA4-div-resto" not in pendientes_de_aprobacion(banco)
    retirado = banco.scalars(select(Ejercicio)).first()
    assert retirado.estado == "retirado"
    assert retirado.motivo_descarte == "versión anterior de la plantilla"


def test_aprobar_una_version_nueva_no_toca_los_ejercicios_de_otra_plantilla(banco):
    aprobar_plantilla(banco, "4B-OA9-suma-igual-den", revisor="Equipo")
    _con_version_nueva(banco, "5B-OA4-div-resto")
    aprobar_plantilla(banco, "5B-OA4-div-resto", revisor="Equipo")
    assert {unidad for unidad, _ in stock_por_celda(banco)} == {"4B-OA9"}


def test_aprobar_dos_veces_no_retira_nada(banco):
    aprobar_plantilla(banco, "5B-OA4-div-resto", revisor="Equipo")
    reponer_parametricos(banco, random.Random(1))
    assert aprobar_plantilla(banco, "5B-OA4-div-resto", revisor="Equipo") == 0
    assert stock_por_celda(banco)[("5B-OA4", 1)] == STOCK_OBJETIVO


def test_la_herramienta_avisa_lo_pendiente_y_repone_al_aprobar(banco, monkeypatch, capsys):
    _con_version_nueva(banco, "5B-OA4-div-resto")
    monkeypatch.setattr("tutor.dominio.banco.SessionLocal", lambda: nullcontext(banco))

    main(["registrar"])
    assert "5B-OA4-div-resto" in capsys.readouterr().out

    main(["aprobar", "5B-OA4-div-resto", "--revisor", "Equipo"])
    assert f"retirados: {3 * STOCK_OBJETIVO}" in capsys.readouterr().out
    assert stock_por_celda(banco)[("5B-OA4", 1)] == STOCK_OBJETIVO


def test_aprobar_una_plantilla_inexistente(banco):
    with pytest.raises(ValueError, match="No existe"):
        aprobar_plantilla(banco, "no-existe", revisor="Equipo")
