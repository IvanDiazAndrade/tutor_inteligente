"""Carga del conjunto de referencia (modelo_dominio.md §7) y su uso como few-shot."""

import pytest
from sqlalchemy import select

from tutor.catalogo import RUTA_POR_DEFECTO as CATALOGO
from tutor.catalogo import cargar_catalogo, leer_catalogo
from tutor.dominio.gold import cargar_gold, leer_gold
from tutor.dominio.verbales import SIN_EJEMPLO, SOLO_LLM, _ejemplo_gold
from tutor.dominio.verificacion import pasos_sin_verificar, verificar, verificar_aritmetica
from tutor.modelos import Ejercicio, Unidad


@pytest.fixture
def catalogo(sesion):
    cargar_catalogo(sesion, leer_catalogo(CATALOGO))
    sesion.commit()


def _gold(sesion) -> list[Ejercicio]:
    return list(sesion.scalars(select(Ejercicio).where(Ejercicio.fuente == "gold")))


def _uno(uso: str, revisado_por: str | None = None, **cambios):
    base = next(g for g in leer_gold() if g.unidad_id == "4B-OA7" and g.uso_gold == uso)
    return base.model_copy(update={"revisado_por": revisado_por, **cambios})


def test_el_archivo_tiene_un_fewshot_por_oa_y_ids_unicos():
    ejercicios = leer_gold()
    fewshot = [g.unidad_id for g in ejercicios if g.uso_gold == "fewshot"]
    assert len(fewshot) == len(set(fewshot)) == 24


@pytest.mark.parametrize("unidad_id", SOLO_LLM)
def test_los_fewshot_de_las_unidades_solo_llm_pasan_la_verificacion(sesion, catalogo, unidad_id):
    # Son el modelo que imita el LLM: si el verificador los rechazara, descartaría lo que genere.
    g = next(g for g in leer_gold() if g.unidad_id == unidad_id and g.uso_gold == "fewshot")
    unidad = sesion.get(Unidad, unidad_id)
    assert verificar(g, unidad.curso, unidad.rango_numerico or {}) is None


@pytest.mark.parametrize("unidad_id", ["4B-OA6", "5B-OA3", "5B-OA4", "6B-OA6"])
def test_los_fewshot_que_separan_numeros_o_dejan_resto_pasan_la_aritmetica(unidad_id):
    """El verificador descartaba su propio ejemplo, y con él lo que el LLM hiciera igual."""
    g = next(g for g in leer_gold() if g.unidad_id == unidad_id and g.uso_gold == "fewshot")
    assert verificar_aritmetica(g) is None
    assert pasos_sin_verificar(g.solucion_referencia) == []


def test_sin_revisar_no_se_carga_nada(sesion, catalogo):
    cuenta = cargar_gold(sesion, [_uno("fewshot"), _uno("validacion")])
    assert cuenta["omitidos (sin revisar)"] == 2
    assert _gold(sesion) == []


def test_borradores_carga_solo_los_fewshot_sin_revisar(sesion, catalogo):
    cargar_gold(sesion, [_uno("fewshot"), _uno("validacion")], borradores=True)
    (fila,) = _gold(sesion)
    assert (fila.uso_gold, fila.estado, fila.revisado_por) == ("fewshot", "borrador", None)


def test_revisado_queda_activo_y_recargar_actualiza_sin_duplicar(sesion, catalogo):
    cargar_gold(sesion, [_uno("fewshot")], borradores=True)
    cargar_gold(sesion, [_uno("fewshot", "Iván Diaz", enunciado="¿Nuevo enunciado?")])
    (fila,) = _gold(sesion)
    assert (fila.estado, fila.revisado_por) == ("activo", "Iván Diaz")
    assert fila.revisado_en is not None
    assert fila.enunciado == "¿Nuevo enunciado?"


def test_el_prompt_usa_el_revisado_y_nunca_el_de_validacion(sesion, catalogo):
    assert _ejemplo_gold(sesion, "4B-OA7") == SIN_EJEMPLO
    cargar_gold(sesion, [_uno("validacion", "Benjamín Ayala")])
    assert _ejemplo_gold(sesion, "4B-OA7") == SIN_EJEMPLO
    cargar_gold(sesion, [_uno("fewshot")], borradores=True)
    assert _uno("fewshot").enunciado in _ejemplo_gold(sesion, "4B-OA7")


def test_el_gold_nunca_se_sirve_ni_saca_el_pronto(sesion, catalogo, cliente, cabecera):
    """En una unidad del curso del estudiante, con el gold revisado y activo: lo único que
    impide servirlo es ser de referencia."""
    base = next(g for g in leer_gold() if g.unidad_id == "5B-OA6" and g.uso_gold == "fewshot")
    cargar_gold(sesion, [base.model_copy(update={"revisado_por": "Benjamín Ayala"})])
    assert [(g.unidad_id, g.estado) for g in _gold(sesion)] == [("5B-OA6", "activo")]

    unidades = cliente.get("/estudiante/unidades", headers=cabecera).json()
    assert next(u for u in unidades if u["id"] == "5B-OA6")["conEjercicios"] is False
    servir = cliente.post("/estudiante/unidades/5B-OA6/ejercicio", headers=cabecera)
    assert servir.status_code == 404
