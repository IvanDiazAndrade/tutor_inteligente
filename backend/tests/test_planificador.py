"""Reposición automática del banco: lo que hace una pasada y cuándo se programa."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from tests.test_llm import _adaptador
from tests.test_verbales import problema_dinero, simulador
from tutor import planificador
from tutor.catalogo import RUTA_POR_DEFECTO, cargar_catalogo, leer_catalogo
from tutor.config import get_settings
from tutor.dominio.banco import STOCK_OBJETIVO, aprobar_plantilla, registrar_plantillas
from tutor.llm.adaptador import AdaptadorLLM
from tutor.modelos import Ejercicio, PasadaReposicion


@pytest.fixture
def base(api_real):
    """Base con una plantilla aprobada y sin ejercicios, con commits de verdad."""
    _, fabrica = api_real
    with fabrica() as sesion:
        cargar_catalogo(sesion, leer_catalogo(RUTA_POR_DEFECTO))
        registrar_plantillas(sesion)
        aprobar_plantilla(sesion, "5B-OA4-div-resto", revisor="Pruebas")
    return fabrica


def _pasadas(fabrica) -> list[PasadaReposicion]:
    with fabrica() as sesion:
        return list(sesion.scalars(select(PasadaReposicion).order_by(PasadaReposicion.id)))


def _candado_libre(motor) -> bool:
    with motor.connect() as otra:
        tomado = otra.scalar(select(func.pg_try_advisory_lock(planificador.CANDADO)))
        if tomado:
            otra.execute(select(func.pg_advisory_unlock(planificador.CANDADO)))
        return tomado


def test_cada_pasada_repone_y_queda_registrada(base, motor):
    assert planificador.ciclo(AdaptadorLLM(None)) is True
    assert planificador.ciclo(AdaptadorLLM(None)) is True

    primera, segunda = _pasadas(base)
    assert (primera.parametricos, segunda.parametricos) == (3 * STOCK_OBJETIVO, 0)
    assert all(p.fin >= p.inicio and p.error is None for p in (primera, segunda))
    with base() as sesion:
        assert sesion.scalar(select(func.count()).select_from(Ejercicio)) == 3 * STOCK_OBJETIVO
    assert _candado_libre(motor)


def test_la_pasada_cuenta_los_verbales(base, monkeypatch):
    solo_una = {"4B-OA3": 1}
    monkeypatch.setattr("tutor.dominio.verbales.OBJETIVO", solo_una)
    proveedor = simulador(lambda n: problema_dinero(n, paso_mal=(n == 1)))
    planificador.ciclo(_adaptador(proveedor))
    [pasada] = _pasadas(base)
    assert (pasada.verbales, pasada.descartados) == (3, 1)


@pytest.mark.parametrize(
    ("paso", "parametricos"),
    [("reponer_parametricos", 0), ("reponer_verbales", 3 * STOCK_OBJETIVO)],
)
def test_una_pasada_que_falla_guarda_el_error_y_suelta_el_candado(
    base, motor, monkeypatch, paso, parametricos
):
    def falla(*_):
        raise RuntimeError("algo se rompió")

    monkeypatch.setattr(planificador, paso, falla)
    with pytest.raises(RuntimeError):
        planificador.ciclo(AdaptadorLLM(None))

    [pasada] = _pasadas(base)
    assert pasada.error == "RuntimeError: algo se rompió" and pasada.fin is not None
    assert pasada.parametricos == parametricos  # lo que alcanzó a hacer
    assert _candado_libre(motor)


def test_si_otro_tiene_el_candado_no_queda_una_pasada(base, motor):
    with motor.connect() as otra:
        otra.execute(select(func.pg_advisory_lock(planificador.CANDADO)))
        try:
            assert planificador.ciclo(AdaptadorLLM(None)) is False
        finally:
            otra.execute(select(func.pg_advisory_unlock(planificador.CANDADO)))
    assert _pasadas(base) == []


@pytest.mark.parametrize("minutos", [60, 1])
def test_la_primera_pasada_corre_poco_despues_del_arranque(monkeypatch, minutos):
    """En el plan gratuito, la instancia se duerme antes de cumplir una hora."""
    ajustes = get_settings().model_copy(update={"reposicion_minutos": minutos})
    monkeypatch.setattr(planificador, "get_settings", lambda: ajustes)
    programado = planificador.iniciar()
    try:
        [trabajo] = programado.get_jobs()
        espera = trabajo.next_run_time - datetime.now(UTC)
        assert timedelta(0) < espera < timedelta(minutes=3)
        assert trabajo.trigger.interval == timedelta(minutes=minutos)
    finally:
        programado.shutdown(wait=False)
