"""Registro e ingreso (CU-1, CU-9; RF-A1–A3, RNF-S1)."""

import math
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, status
from psycopg.errors import LockNotAvailable
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from tutor.config import get_settings
from tutor.esquemas import (
    ApoderadoCreado,
    IngresoApoderado,
    IngresoEstudiante,
    RegistroApoderado,
    Token,
)
from tutor.limites import limitar_ingreso, limitar_registro
from tutor.modelos import Apoderado, Estudiante
from tutor.seguridad import SesionBD, crear_token, hashear, verificar

router = APIRouter(prefix="/auth", tags=["autenticación"])

CORREO_OCUPADO = "Ese correo ya tiene una cuenta."
PIN_INCORRECTO = "Ese PIN no es. Prueba otra vez."
PERFIL_OCUPADO = "Espera un momento e intenta otra vez."

# Hash de relleno: si el correo no existe se verifica igual, para que el tiempo de respuesta
# no revele qué correos están registrados.
_HASH_RELLENO = hashear("relleno-para-igualar-tiempos")


def _contar(cantidad: int, unidad: str) -> str:
    return f"{cantidad} {unidad}" if cantidad == 1 else f"{cantidad} {unidad}s"


def aviso_de_bloqueo(falta: timedelta) -> str:
    """Cuánto falta para volver a intentar. Se redondea hacia arriba: si el niño espera lo que
    dice el aviso, el bloqueo ya terminó."""
    horas, minutos = divmod(math.ceil(falta.total_seconds() / 60), 60)
    partes = [_contar(horas, "hora")] if horas else []
    if minutos:
        partes.append(_contar(minutos, "minuto"))
    return f"Espera {' y '.join(partes)}, o pide ayuda a tu apoderado."


@router.post(
    "/apoderado/registro", status_code=status.HTTP_201_CREATED, response_model=ApoderadoCreado
)
def registrar_apoderado(datos: RegistroApoderado, sesion: SesionBD, peticion: Request) -> Apoderado:
    limitar_registro(peticion)
    if sesion.scalar(select(Apoderado).where(Apoderado.email == datos.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, CORREO_OCUPADO)
    apoderado = Apoderado(email=datos.email, password_hash=hashear(datos.contrasena))
    sesion.add(apoderado)
    try:
        sesion.commit()
    except IntegrityError as error:  # otro registro con el mismo correo llegó a la vez
        raise HTTPException(status.HTTP_409_CONFLICT, CORREO_OCUPADO) from error
    return apoderado


@router.post("/apoderado/login", response_model=Token)
def ingresar_apoderado(datos: IngresoApoderado, sesion: SesionBD, peticion: Request) -> Token:
    limitar_ingreso(peticion, datos.email)
    apoderado = sesion.scalar(select(Apoderado).where(Apoderado.email == datos.email))
    valido = verificar(datos.contrasena, apoderado.password_hash if apoderado else _HASH_RELLENO)
    if apoderado is None or not valido:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Correo o contraseña incorrectos.")
    token = crear_token(apoderado.id, "apoderado", apoderado.token_version)
    return Token(token=token, rol="apoderado")


@router.post("/estudiante/login", response_model=Token)
def ingresar_estudiante(datos: IngresoEstudiante, sesion: SesionBD) -> Token:
    """Perfil + PIN (RF-A3). Tras varios PIN incorrectos el perfil se bloquea unos minutos:
    un PIN de 4 dígitos sin bloqueo se adivina en poco tiempo (modelo_base_datos.md §1).

    La fila se reserva al leerla, para que las peticiones simultáneas no eludan la cuenta de
    fallos. Si ya está reservada se responde 423 sin esperar: una fila de espera dejaría que un
    ataque ocupe todas las conexiones a la base."""
    ajustes = get_settings()
    ahora = datetime.now(UTC)
    try:
        # key_share: no choca con guardar un intento, que solo apunta a esta fila.
        estudiante = sesion.get(
            Estudiante, datos.estudiante_id, with_for_update={"nowait": True, "key_share": True}
        )
    except OperationalError as error:
        if not isinstance(error.orig, LockNotAvailable):
            raise
        raise HTTPException(status.HTTP_423_LOCKED, PERFIL_OCUPADO) from error
    if estudiante is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, PIN_INCORRECTO)
    if estudiante.bloqueado_hasta and estudiante.bloqueado_hasta > ahora:
        falta = estudiante.bloqueado_hasta - ahora
        raise HTTPException(status.HTTP_423_LOCKED, aviso_de_bloqueo(falta))

    if verificar(datos.pin, estudiante.pin_hash):
        estudiante.pin_fallos = 0
        estudiante.pin_bloqueos = 0
        estudiante.bloqueado_hasta = None
        sesion.commit()
        token = crear_token(estudiante.id, "estudiante", estudiante.token_version)
        return Token(token=token, rol="estudiante")

    estudiante.pin_fallos += 1
    if estudiante.pin_fallos >= ajustes.pin_max_fallos:
        estudiante.pin_fallos = 0
        duplicaciones = min(estudiante.pin_bloqueos, ajustes.pin_max_duplicaciones)
        duracion = timedelta(minutes=ajustes.pin_minutos_bloqueo * 2**duplicaciones)
        estudiante.bloqueado_hasta = ahora + duracion
        estudiante.pin_bloqueos += 1
        sesion.commit()
        raise HTTPException(status.HTTP_423_LOCKED, aviso_de_bloqueo(duracion))
    sesion.commit()
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, PIN_INCORRECTO)
