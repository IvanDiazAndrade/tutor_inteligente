"""Peticiones simultáneas y LLM lento: conexiones y commits de verdad (fixture `api_real`)."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, func, select

from tests.conftest import UNIDAD, crear_estudiante_con_banco
from tutor import limites
from tutor.llm.adaptador import AdaptadorLLM, PasosNarrados, get_adaptador
from tutor.llm.proveedores import ProveedorSimulado
from tutor.main import app
from tutor.modelos import (
    Apoderado,
    DominioOA,
    Ejercicio,
    EjercicioServido,
    Estudiante,
    Intento,
    LlamadaLLM,
    Sesion,
)
from tutor.rutas import apoderado as rutas_apoderado
from tutor.rutas import auth
from tutor.seguridad import crear_token, hashear, verificar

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


# PIN ----------------------------------------------------------------------------------------


@pytest.fixture
def perfil(api_real):
    """(cliente, fábrica, id) de un estudiante cuyo PIN es 1234."""
    cliente, fabrica = api_real
    with fabrica() as bd:
        estudiante = Estudiante(
            apoderado=Apoderado(email="pin@ejemplo.cl", password_hash="x"),
            alias="Vale",
            curso=5,
            pin_hash=hashear("1234"),
        )
        bd.add(estudiante)
        bd.commit()
        return cliente, fabrica, estudiante.id


def _entrar(cliente, estudiante_id, pin: str):
    cuerpo = {"estudianteId": str(estudiante_id), "pin": pin}
    return cliente.post("/auth/estudiante/login", json=cuerpo)


def test_las_peticiones_simultaneas_no_eluden_el_bloqueo_del_pin(perfil, monkeypatch):
    """Cada ráfaga evalúa pocos PIN, y entre todas nunca más de los 5 permitidos."""
    cliente, fabrica, estudiante_id = perfil
    evaluados = []

    def contar(pin, hash_guardado):
        evaluados.append(pin)
        return verificar(pin, hash_guardado)

    monkeypatch.setattr(auth, "verificar", contar)
    estados = []
    for _ in range(6):
        estados += [
            r.status_code for r in _a_la_vez(lambda: _entrar(cliente, estudiante_id, "0000"), 40)
        ]

    assert len(evaluados) == 5
    assert estados.count(401) == 4 and estados.count(423) == len(estados) - 4
    with fabrica() as bd:
        assert bd.get(Estudiante, estudiante_id).bloqueado_hasta is not None


def test_el_ingreso_no_espera_si_el_perfil_esta_ocupado(perfil):
    """Esperar el turno dejaría que un ataque ocupe todas las conexiones a la base."""
    cliente, fabrica, estudiante_id = perfil
    with fabrica() as otra:
        otra.get(Estudiante, estudiante_id, with_for_update=True)
        with ThreadPoolExecutor(1) as hilo:
            pedido = hilo.submit(_entrar, cliente, estudiante_id, "1234")
            try:
                respuesta = pedido.result(timeout=3)
            except TimeoutError:
                respuesta = None
            otra.rollback()
    assert respuesta is not None, "el ingreso se quedó esperando"
    # No hay un bloqueo que cumplir, así que el aviso no menciona minutos.
    assert respuesta.status_code == 423
    assert respuesta.json()["detail"] == "Espera un momento e intenta otra vez."
    assert _entrar(cliente, estudiante_id, "1234").status_code == 200


def test_practicar_no_impide_ingresar(perfil):
    """Guardar un intento reserva apenas la clave del estudiante: no debe dar un 423."""
    cliente, fabrica, estudiante_id = perfil
    with fabrica() as otra:
        otra.get(Estudiante, estudiante_id, with_for_update={"read": True, "key_share": True})
        assert _entrar(cliente, estudiante_id, "1234").status_code == 200


def test_el_pin_nuevo_borra_un_bloqueo_que_llega_a_la_vez(perfil, monkeypatch):
    cliente, fabrica, estudiante_id = perfil

    def mientras_tanto(pin):
        for _ in range(5):
            _entrar(cliente, estudiante_id, "0000")
        return hashear(pin)

    monkeypatch.setattr(rutas_apoderado, "hashear", mientras_tanto)
    with fabrica() as bd:
        dueno = bd.get(Estudiante, estudiante_id).apoderado_id
    respuesta = cliente.patch(
        f"/apoderado/estudiantes/{estudiante_id}",
        json={"alias": "Vale M", "curso": 6, "pin": "9876"},
        headers={"Authorization": f"Bearer {crear_token(dueno, 'apoderado')}"},
    )
    assert respuesta.json()["alias"] == "Vale M" and respuesta.json()["curso"] == 6
    assert _entrar(cliente, estudiante_id, "9876").status_code == 200


# Altas y ejercicios servidos ----------------------------------------------------------------


def test_registrar_el_mismo_correo_a_la_vez_crea_una_sola_cuenta(api_real, monkeypatch):
    monkeypatch.setattr(limites.REGISTRO_POR_IP, "maximo", 100)
    cliente, fabrica = api_real
    cuenta = {"email": "a@ejemplo.cl", "contrasena": "clave-segura-1"}
    respuestas = _a_la_vez(lambda: cliente.post("/auth/apoderado/registro", json=cuenta), 8)

    assert sorted(r.status_code for r in respuestas) == [201] + [409] * 7
    with fabrica() as bd:
        assert bd.scalar(select(func.count()).select_from(Apoderado)) == 1


def test_crear_estudiantes_a_la_vez_respeta_el_maximo(api_real):
    cliente, fabrica = api_real
    with fabrica() as bd:
        apoderado = Apoderado(email="a@ejemplo.cl", password_hash="x")
        bd.add(apoderado)
        bd.commit()
        cabecera = {"Authorization": f"Bearer {crear_token(apoderado.id, 'apoderado')}"}
    nuevo = {"alias": "Vale", "curso": 5, "pin": "1234"}
    respuestas = _a_la_vez(
        lambda: cliente.post("/apoderado/estudiantes", json=nuevo, headers=cabecera), 8
    )

    assert sorted(r.status_code for r in respuestas) == [201] * 3 + [409] * 5
    with fabrica() as bd:
        assert bd.scalar(select(func.count()).select_from(Estudiante)) == 3


def test_servir_a_la_vez_en_una_unidad_nueva(api_real):
    cliente, fabrica = api_real
    with fabrica() as bd:
        estudiante_id = crear_estudiante_con_banco(bd).id
    cabecera = {"Authorization": f"Bearer {crear_token(estudiante_id, 'estudiante')}"}
    ruta = f"/estudiante/unidades/{UNIDAD}/ejercicio"
    respuestas = _a_la_vez(lambda: cliente.post(ruta, headers=cabecera), 6)

    assert [r.status_code for r in respuestas] == [201] * 6
    with fabrica() as bd:
        assert bd.scalar(select(func.count()).select_from(DominioOA)) == 1
        assert bd.scalar(select(func.count()).select_from(Sesion)) == 1
        estados = bd.scalars(select(EjercicioServido.estado)).all()
        assert sorted(estados) == ["abandonado"] * 5 + ["en_curso"]


def test_responder_y_pedir_otro_ejercicio_a_la_vez_no_se_traban(practica):
    """Las dos operaciones reservan filas: en orden contrario, la base abortaría una (500)."""
    ruta = f"/estudiante/unidades/{UNIDAD}/ejercicio"

    def otro():
        return practica.cliente.post(ruta, headers=practica.cabecera)

    turnos = iter([otro, lambda: practica.responder(practica.correcta)] * 18)
    for _ in range(6):
        estados = {r.status_code for r in _a_la_vez(lambda: next(turnos)(), 6)}
        assert estados <= {200, 201, 409}
        practica.servido_id = otro().json()["servidoId"]
        with practica.fabrica() as bd:
            servido = bd.get(EjercicioServido, practica.servido_id)
            practica.correcta = bd.get(Ejercicio, servido.ejercicio_id).respuesta_final
