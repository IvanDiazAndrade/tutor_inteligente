"""Reintentos seguros de las acciones del ejercicio (cabecera `Idempotency-Key`).

Si la app se rinde o pierde la conexión, no sabe si el servidor procesó la petición. Al
reintentar con la misma clave recibe la respuesta ya guardada, sin repetir el efecto (otro
intento, otra pista descontada). Sin clave no se guarda nada.

Se usa con el ejercicio servido bloqueado: así dos reintentos simultáneos no compiten.
"""

import uuid
from typing import Any

from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.orm import Session

from tutor.modelos import RespuestaGuardada


def buscar(
    sesion: Session, servido_id: uuid.UUID, operacion: str, clave: str | None
) -> dict[str, Any] | None:
    if clave is None:
        return None
    guardada = sesion.get(RespuestaGuardada, (servido_id, operacion, clave))
    return guardada.respuesta if guardada else None


def guardar(
    sesion: Session, servido_id: uuid.UUID, operacion: str, clave: str | None, respuesta: BaseModel
) -> None:
    """Se confirma junto con los cambios de la operación: o quedan los dos, o ninguno."""
    if clave is not None:
        sesion.add(
            RespuestaGuardada(
                ejercicio_servido_id=servido_id,
                operacion=operacion,
                clave=clave,
                respuesta=respuesta.model_dump(mode="json"),
            )
        )


def reemplazar(
    sesion: Session, servido_id: uuid.UUID, operacion: str, clave: str | None, respuesta: BaseModel
) -> None:
    """Cambia la respuesta local por la definitiva, con el texto del LLM. Si mientras tanto se
    borró el perfil, no hay fila que cambiar y no pasa nada."""
    if clave is not None:
        sesion.execute(
            update(RespuestaGuardada)
            .where(
                RespuestaGuardada.ejercicio_servido_id == servido_id,
                RespuestaGuardada.operacion == operacion,
                RespuestaGuardada.clave == clave,
            )
            .values(respuesta=respuesta.model_dump(mode="json"))
            .execution_options(synchronize_session=False)
        )
