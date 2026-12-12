"""Peticiones simultáneas y LLM lento: conexiones y commits de verdad (fixture `api_real`)."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, func, select

from tests.conftest import UNIDAD, crear_estudiante_con_banco
from tutor.llm.adaptador import AdaptadorLLM, PasosNarrados, get_adaptador
from tutor.llm.proveedores import ProveedorSimulado
from tutor.main import app
from tutor.modelos import (
    DominioOA,
    Ejercicio,
    EjercicioServido,
    Estudiante,
    Intento,
    LlamadaLLM,
    Sesion,
)
from tutor.seguridad import crear_token

PETICIONES = 10


class Practica:
    """Un estudiante con un ejercicio en curso, sobre la API real."""

    def __init__(self, cliente, fabrica):
        self.cliente, self.fabrica = cliente, fabrica
        with fabrica() as bd:
            self.estudiante_id = crear_estudiante_con_banco(bd).id
        token = crear_token(self.estudiante_id, "estudiante")
        self.cabecera = {"Authorization": f"Bearer {token}"}
        ruta = f"/estudiante/unidades/{UNIDAD}/ejercicio"
        self.servido_id = cliente.post(ruta, headers=self.cabecera).json()["servidoId"]
        with fabrica() as bd:
            servido = bd.get(EjercicioServido, self.servido_id)
            self.correcta = bd.get(Ejercicio, servido.ejercicio_id).respuesta_final
        self.incorrecta = str(int(self.correcta) + 500)

    def pedir(self, operacion: str, cuerpo: dict | None = None):
        return self.cliente.post(
            f"/estudiante/servidos/{self.servido_id}/{operacion}",
            json=cuerpo,
            headers=self.cabecera,
        )

    def responder(self, respuesta: str):
        return self.pedir("respuestas", {"respuesta": respuesta, "tiempoSegundos": 5})


@pytest.fixture
def practica(api_real) -> Practica:
    return Practica(*api_real)


def _con_llm(funcion: Callable) -> None:
    adaptador = AdaptadorLLM(ProveedorSimulado(funcion=funcion), esperar=lambda _: None)
    app.dependency_overrides[get_adaptador] = lambda: adaptador


def _a_la_vez(accion: Callable, veces: int) -> list:
    barrera = threading.Barrier(veces)

    def correr(_):
        barrera.wait()
        return accion()

    with ThreadPoolExecutor(veces) as hilos:
        return list(hilos.map(correr, range(veces)))


# LLM lento ----------------------------------------------------------------------------------


def test_no_retiene_una_conexion_mientras_responde_el_llm(practica, motor):
    """Con la conexión tomada, unas pocas pistas lentas dejan sin base a toda la API."""
    en_uso = []

    def lento(solicitud):
        en_uso.append(motor.pool.checkedout())
        if solicitud.esquema is not None:
            return PasosNarrados(pasos=["Un paso."])
        return "Piensa en grupos iguales."

    _con_llm(lento)
    for _ in range(3):
        assert practica.responder(practica.incorrecta).status_code == 200
    assert practica.pedir("pistas").status_code == 200
    assert practica.pedir("no-entiendo").status_code == 200
    assert practica.pedir("resolver-juntos").status_code == 200
    assert en_uso == [0] * len(en_uso) and len(en_uso) >= 6


def test_lo_respondido_queda_guardado_antes_de_llamar_al_llm(practica):
    """Si el servidor se cae durante la llamada, el intento del niño no se pierde."""
    vistos = []

    def lento(_solicitud):
        with practica.fabrica() as otra:
            vistos.append(otra.scalar(select(func.count()).select_from(Intento)))
        return "Piensa en grupos iguales."

    _con_llm(lento)
    practica.responder(practica.incorrecta)
    assert vistos == [1]


@pytest.mark.parametrize("operacion", ["respuestas", "pistas", "no-entiendo"])
def test_borrar_el_perfil_mientras_responde_el_llm(practica, operacion):
    def borra(_solicitud):
        with practica.fabrica() as otra:
            otra.execute(delete(Estudiante).where(Estudiante.id == practica.estudiante_id))
            otra.commit()
        return "Piensa en grupos iguales, {nombre}."

    _con_llm(borra)
    cuerpo = {"respuesta": practica.incorrecta, "tiempoSegundos": 5}
    respuesta = practica.pedir(operacion, cuerpo if operacion == "respuestas" else None)

    assert respuesta.status_code == 200 and "Vale" in respuesta.json()["mensaje"]
    with practica.fabrica() as bd:
        # El gasto se registra igual (cuenta para el tope), sin la sesión que ya no existe.
        llamada = bd.scalars(select(LlamadaLLM)).one()
        assert llamada.resultado == "ok" and llamada.costo_usd > 0
        assert llamada.sesion_id is None


def test_no_entiendo_deja_registrada_la_llamada(practica):
    _con_llm(lambda _: "Piensa en grupos iguales.")
    practica.pedir("no-entiendo")
    with practica.fabrica() as otra:
        assert otra.scalar(select(func.count()).select_from(LlamadaLLM)) == 1


# Peticiones simultáneas --------------------------------------------------------------------


def test_una_respuesta_simultanea_se_registra_una_sola_vez(practica):
    respuestas = _a_la_vez(lambda: practica.responder(practica.correcta), PETICIONES)

    assert sorted(r.status_code for r in respuestas) == [200] + [409] * (PETICIONES - 1)
    with practica.fabrica() as bd:
        puntos = bd.scalars(select(Intento.puntos)).all()
        assert len(puntos) == 1
        assert bd.get(Estudiante, practica.estudiante_id).puntaje_total == sum(puntos)
        assert bd.scalar(select(Sesion.puntaje_obtenido)) == sum(puntos)
        assert bd.scalar(select(DominioOA.intentos_en_unidad)) == 1


def test_los_fallos_simultaneos_se_cuentan_todos(practica):
    _a_la_vez(lambda: practica.responder(practica.incorrecta), 4)
    with practica.fabrica() as bd:
        assert bd.get(EjercicioServido, practica.servido_id).fallos == 4
        assert bd.scalar(select(DominioOA.intentos_en_unidad)) == 4


def test_tres_pistas_simultaneas_son_tres_pistas_distintas(practica):
    respuestas = _a_la_vez(lambda: practica.pedir("pistas"), 3)

    assert {r.json()["numero"] for r in respuestas} == {1, 2, 3}
    with practica.fabrica() as bd:
        assert bd.get(EjercicioServido, practica.servido_id).pistas_usadas == 3
