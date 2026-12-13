"""Base de datos de pruebas.

Las pruebas usan una base aparte (tutor_test) que se recrea en cada ejecución con todas las
migraciones, así nunca tocan los datos de desarrollo. Si PostgreSQL no está disponible, las
pruebas que la necesitan se saltan (docker compose up -d para levantarlo); en la CI, en cambio,
fallan: saltarlas dejaría la integración en verde sin haber probado la API.
"""

import os
import random
from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

URL_PRUEBAS = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://tutor:tutor@127.0.0.1:5432/tutor_test"
)
# Debe fijarse antes de importar tutor.*: la configuración se lee una sola vez.
os.environ["DATABASE_URL"] = URL_PRUEBAS
# Lo demás también se fija, para que un .env o una variable del equipo no cambien el resultado.
os.environ["REPOSICION_MINUTOS"] = "0"
os.environ["OPENAI_API_KEY"] = ""
os.environ["JWT_SECRET"] = "secreto-solo-para-pruebas-0123456789abcdef"

# Como tutor.db.SessionLocal: las peticiones de las pruebas usan las opciones de producción.
OPCIONES_SESION = {"autoflush": False, "expire_on_commit": False}

UNIDAD = "5B-OA4"  # división con resto: respuesta numérica


def exigir_base_de_pruebas(url: str) -> None:
    """La base se borra entera antes de cada ejecución: solo se acepta una de pruebas."""
    nombre = make_url(url).database or ""
    if not nombre.endswith("_test"):
        raise ValueError(f"La base de pruebas debe terminar en _test, y es «{nombre}».")


def _recrear_base() -> None:
    exigir_base_de_pruebas(URL_PRUEBAS)
    url = make_url(URL_PRUEBAS)
    with psycopg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        dbname="postgres",
        connect_timeout=3,
        autocommit=True,
    ) as conexion:
        conexion.execute(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)')
        conexion.execute(f'CREATE DATABASE "{url.database}"')


def preparar_base() -> None:
    try:
        _recrear_base()
    except psycopg.OperationalError as error:
        if os.environ.get("CI"):
            pytest.fail(f"La CI necesita PostgreSQL y no se pudo conectar: {error}")
        pytest.skip("PostgreSQL no está disponible (docker compose up -d)")


@pytest.fixture(autouse=True)
def _limites_en_cero():
    """Los límites de intentos viven en memoria: sin esto, una prueba bloquearía a la siguiente."""
    from tutor import limites

    limites.reiniciar()


@pytest.fixture(scope="session")
def motor():
    preparar_base()

    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")
    motor = create_engine(URL_PRUEBAS)
    yield motor
    motor.dispose()


@pytest.fixture
def sesion(motor) -> Iterator[Session]:
    """Sesión dentro de una transacción que se deshace al final: cada prueba parte limpia."""
    with motor.connect() as conexion:
        transaccion = conexion.begin()
        with Session(bind=conexion, join_transaction_mode="create_savepoint") as s:
            yield s
        transaccion.rollback()


@pytest.fixture
def cliente(sesion):
    """Cliente HTTP de la API, con una sesión nueva por petición, como en producción.

    Todas comparten la conexión de `sesion`, así que los cambios se deshacen al final; pero lo
    que una petición no guarda con commit no lo ven ni las siguientes ni la prueba.
    """
    from fastapi.testclient import TestClient

    from tutor.db import get_session
    from tutor.llm.adaptador import AdaptadorLLM, get_adaptador
    from tutor.main import app

    def sesion_por_peticion() -> Iterator[Session]:
        sesion.commit()  # lo que preparó la prueba, visible para la petición
        with Session(
            bind=sesion.get_bind(), join_transaction_mode="create_savepoint", **OPCIONES_SESION
        ) as propia:
            yield propia
        sesion.expire_all()  # la prueba vuelve a leer lo que quedó guardado

    app.dependency_overrides[get_session] = sesion_por_peticion
    # Sin proveedor: las pruebas nunca llaman a OpenAI, aunque haya una clave en .env.
    # Las que prueban el LLM reemplazan este override con un ProveedorSimulado.
    app.dependency_overrides[get_adaptador] = lambda: AdaptadorLLM(None)
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def api_real(motor):
    """(cliente, fábrica de sesiones) con conexiones independientes y commits de verdad.

    Para lo que no se puede probar dentro de una sola transacción: concurrencia y persistencia.
    Vacía las tablas al terminar. No se combina con `sesion` ni `cliente`, cuya transacción
    abierta bloquearía esa limpieza.
    """
    from fastapi.testclient import TestClient

    from tutor.db import get_session
    from tutor.llm.adaptador import AdaptadorLLM, get_adaptador
    from tutor.main import app

    fabrica = sessionmaker(bind=motor, **OPCIONES_SESION)

    def sesion_por_peticion() -> Iterator[Session]:
        with fabrica() as propia:
            yield propia

    app.dependency_overrides[get_session] = sesion_por_peticion
    app.dependency_overrides[get_adaptador] = lambda: AdaptadorLLM(None)
    try:
        yield TestClient(app), fabrica
    finally:
        app.dependency_overrides.clear()
        with motor.begin() as conexion:
            conexion.execute(text("SET LOCAL lock_timeout = '5s'"))
            conexion.execute(
                text(
                    "TRUNCATE apoderado, unidad, plantilla, ejercicio, llamada_llm, "
                    "evento_filtro, pasada_reposicion CASCADE"
                )
            )


def crear_estudiante_con_banco(sesion: Session):
    """Estudiante de 5° con el banco de 5B-OA4 (división con resto) listo para practicar."""
    from tutor.catalogo import RUTA_POR_DEFECTO, cargar_catalogo, leer_catalogo
    from tutor.dominio.banco import aprobar_plantilla, registrar_plantillas, reponer_parametricos
    from tutor.modelos import Apoderado, Estudiante

    cargar_catalogo(sesion, leer_catalogo(RUTA_POR_DEFECTO))
    registrar_plantillas(sesion)
    aprobar_plantilla(sesion, "5B-OA4-div-resto", revisor="Pruebas")
    reponer_parametricos(sesion, random.Random(11))
    estudiante = Estudiante(
        apoderado=Apoderado(email="e@ejemplo.cl", password_hash="x"),
        alias="Vale",
        curso=5,
        pin_hash="x",
    )
    sesion.add(estudiante)
    sesion.commit()
    return estudiante


@pytest.fixture
def estudiante(sesion):
    return crear_estudiante_con_banco(sesion)


@pytest.fixture
def cabecera(estudiante) -> dict[str, str]:
    from tutor.seguridad import crear_token

    return {"Authorization": f"Bearer {crear_token(estudiante.id, 'estudiante')}"}
