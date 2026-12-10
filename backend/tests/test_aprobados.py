"""Los problemas aprobados viajan en un archivo y se cargan en otra base (aprobados.py)."""

import random

import pytest
from sqlalchemy import select

from tests.test_llm import _adaptador
from tests.test_verbales import simulador
from tutor.catalogo import RUTA_POR_DEFECTO, cargar_catalogo, leer_catalogo
from tutor.dominio import aprobados, revision
from tutor.dominio.verbales import reponer_verbales
from tutor.modelos import Ejercicio


@pytest.fixture
def con_aprobados(sesion):
    """Dos problemas aprobados y uno que espera revisión."""
    cargar_catalogo(sesion, leer_catalogo(RUTA_POR_DEFECTO))
    sesion.commit()
    reponer_verbales(sesion, _adaptador(simulador()), random.Random(1), ["4B-OA3"])
    a, b, _ = revision.pendientes(sesion)
    revision.aprobar(sesion, a, "Benjamín Ayala (con pre-revisión IA)")
    revision.aprobar(sesion, b, "Ivan Diaz")
    return [a, b]


def _llm(sesion) -> list[Ejercicio]:
    return list(sesion.scalars(select(Ejercicio).where(Ejercicio.fuente == "llm")))


def test_exporta_solo_los_aprobados_con_su_firma(sesion, con_aprobados, tmp_path):
    filas = aprobados.exportar(sesion)
    assert {f["id"] for f in filas} == {str(e.id) for e in con_aprobados}
    assert {f["revisado_por"] for f in filas} == {
        "Benjamín Ayala (con pre-revisión IA)",
        "Ivan Diaz",
    }
    aprobados.escribir(filas, tmp_path / "a.yaml")
    assert aprobados.leer(tmp_path / "a.yaml") == filas


def test_importar_en_otra_base_los_deja_activos_con_el_mismo_id(sesion, con_aprobados):
    filas = aprobados.exportar(sesion)
    for e in _llm(sesion):
        sesion.delete(e)
    sesion.commit()
    assert aprobados.importar(sesion, filas) == 2
    cargados = _llm(sesion)
    assert {str(e.id) for e in cargados} == {f["id"] for f in filas}
    assert all(e.estado == "activo" and e.revisado_por and e.revisado_en for e in cargados)


def test_importar_de_nuevo_no_duplica_ni_reactiva_un_retirado(sesion, con_aprobados):
    filas = aprobados.exportar(sesion)
    assert aprobados.importar(sesion, filas) == 0
    revision.descartar(sesion, con_aprobados[0], "Ivan Diaz", "se retiró en producción")
    assert aprobados.importar(sesion, filas) == 0
    assert con_aprobados[0].estado == "retirado"


def test_sin_archivo_no_hay_nada_que_importar(tmp_path):
    assert aprobados.leer(tmp_path / "no-existe.yaml") == []


def test_el_archivo_del_repositorio_es_valido():
    filas = aprobados.leer()
    assert filas, "datos/verbales_aprobados.yaml debería traer los problemas aprobados"
    assert len({f["id"] for f in filas}) == len(filas)
    assert all(f["revisado_por"] for f in filas)
