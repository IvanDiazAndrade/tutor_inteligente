"""Punto de entrada de la API REST."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC

from fastapi import FastAPI, Response
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from tutor import __version__, planificador
from tutor.config import get_settings
from tutor.db import engine
from tutor.esquemas import Listo, Salud
from tutor.lecciones import lecciones
from tutor.llm.adaptador import get_adaptador
from tutor.modelos import PasadaReposicion
from tutor.rutas import apoderado, auth, ejercicios, estudiante
from tutor.seguridad import exigir_secreto_seguro

# Sin esto, Python descarta los mensajes informativos: no se vería si el banco se repone.
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tutor")


@asynccontextmanager
async def ciclo_de_vida(_: FastAPI) -> AsyncIterator[None]:
    """Revisa la configuración y programa la reposición del banco mientras la API está arriba
    (REPOSICION_MINUTOS).

    Sin un secreto propio o con un archivo de lecciones inválido, no arranca. Sin clave del LLM o
    con un prompt malo sí, porque el tutor sigue con sus mensajes locales: solo lo avisa."""
    exigir_secreto_seguro(get_settings())
    lecciones()
    adaptador = get_adaptador()
    if not adaptador.habilitado:
        log.warning("Falta OPENAI_API_KEY: el tutor usa solo sus mensajes locales.")
    for error in adaptador.validar_prompts():
        log.error("Prompt con errores, se usará el mensaje local: %s", error)
    programado = planificador.iniciar()
    yield
    if programado:
        programado.shutdown(wait=False)


app = FastAPI(title="Tutor Inteligente", version=__version__, lifespan=ciclo_de_vida)
app.include_router(auth.router)
app.include_router(apoderado.router)
app.include_router(estudiante.router)
app.include_router(ejercicios.router)


def _base_responde() -> bool:
    try:
        with engine.connect() as conexion:
            conexion.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        return False


def _ultima_reposicion() -> str | None:
    try:
        with engine.connect() as conexion:
            fin = conexion.scalar(
                select(func.max(PasadaReposicion.fin)).where(PasadaReposicion.error.is_(None))
            )
    except SQLAlchemyError:
        return None
    return fin.astimezone(UTC).isoformat(timespec="seconds") if fin else None


@app.get("/salud")
def salud() -> Salud:
    """Confirma que la API está arriba e informa su estado, sin llamar al LLM. Responde 200
    aunque la base esté caída: Render la usa para reiniciar el servicio, y reiniciarlo no
    arregla la base. Para monitorear está /listo."""
    hay_base = _base_responde()
    return Salud(
        estado="ok",
        version=__version__,
        base_datos="ok" if hay_base else "sin conexión",
        llm="activo" if get_settings().openai_api_key.get_secret_value() else "sin clave",
        ultima_reposicion=_ultima_reposicion() if hay_base else None,
    )


@app.get("/listo", responses={503: {"model": Listo, "description": "La base no responde"}})
def listo(respuesta: Response) -> Listo:
    """Si la API puede atender a los niños: 503 cuando la base de datos no responde."""
    hay_base = _base_responde()
    if not hay_base:
        respuesta.status_code = 503
    return Listo(listo=hay_base)
