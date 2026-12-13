"""Contraseñas, PIN y tokens (RF-A2, RNF-S1).

Contraseñas y PIN se guardan con bcrypt (hash + salt). Los tokens son JWT firmados con
HS256 y llevan solo el id y el rol: ningún dato personal viaja en ellos.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from tutor.config import Settings, get_settings
from tutor.db import get_session
from tutor.modelos import Apoderado, Estudiante

Rol = Literal["apoderado", "estudiante"]
ALGORITMO = "HS256"

# bcrypt solo considera los primeros 72 bytes: se valida el largo antes de llegar aquí.
MAX_BYTES_BCRYPT = 72


def hashear(secreto: str) -> str:
    return bcrypt.hashpw(secreto.encode(), bcrypt.gensalt()).decode()


def verificar(secreto: str, hash_guardado: str) -> bool:
    return bcrypt.checkpw(secreto.encode(), hash_guardado.encode())


# Secretos que están o estuvieron escritos en el repositorio, que es público.
SECRETOS_PUBLICOS = {
    "cambiar-por-un-valor-largo-y-aleatorio",
    "solo-para-desarrollo-no-usar-en-produccion-0123456789",
}


def exigir_secreto_seguro(ajustes: Settings) -> None:
    """Con un secreto corto o conocido, cualquiera podría falsificar tokens: mejor no arrancar."""
    secreto = ajustes.jwt_secret.get_secret_value().strip()
    if len(secreto) < 32 or secreto in SECRETOS_PUBLICOS:
        raise RuntimeError(
            "Falta un JWT_SECRET propio, de al menos 32 caracteres. Genera uno con "
            'python -c "import secrets; print(secrets.token_urlsafe(32))" y guárdalo en '
            "backend/.env o en las variables del servidor."
        )


def crear_token(sujeto: uuid.UUID, rol: Rol, version: int = 0) -> str:
    """`version`: la token_version de la cuenta. Si después cambia, el token deja de servir."""
    ajustes = get_settings()
    minutos = (
        ajustes.jwt_minutos_apoderado if rol == "apoderado" else ajustes.jwt_minutos_estudiante
    )
    ahora = datetime.now(UTC)
    carga = {
        "sub": str(sujeto),
        "rol": rol,
        "ver": version,
        "iat": ahora,
        "exp": ahora + timedelta(minutes=minutos),
    }
    return jwt.encode(carga, ajustes.jwt_secret.get_secret_value(), algorithm=ALGORITMO)


_bearer = HTTPBearer(auto_error=False)

NO_AUTENTICADO = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Hay que iniciar sesión.",
    headers={"WWW-Authenticate": "Bearer"},
)


def _sujeto_del_token(
    credenciales: HTTPAuthorizationCredentials | None, rol: Rol
) -> tuple[uuid.UUID, int]:
    """El id de la cuenta y la versión con que se emitió el token."""
    if credenciales is None:
        raise NO_AUTENTICADO
    try:
        carga = jwt.decode(
            credenciales.credentials,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=[ALGORITMO],
            options={"require": ["exp", "sub"]},
        )
        sujeto = uuid.UUID(carga["sub"])
        version = int(carga.get("ver", 0))  # los emitidos antes del 13-dic-2026 no la traen
    except (jwt.PyJWTError, ValueError, TypeError, KeyError) as error:
        raise NO_AUTENTICADO from error
    if carga.get("rol") != rol:
        # Un token válido de otro rol: autenticado, pero sin permiso para esta ruta.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Ruta de otro rol.")
    return sujeto, version


Credenciales = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
SesionBD = Annotated[Session, Depends(get_session)]


def apoderado_actual(credenciales: Credenciales, sesion: SesionBD) -> Apoderado:
    sujeto, version = _sujeto_del_token(credenciales, "apoderado")
    apoderado = sesion.get(Apoderado, sujeto)
    if apoderado is None or apoderado.token_version != version:
        raise NO_AUTENTICADO
    return apoderado


def estudiante_actual(credenciales: Credenciales, sesion: SesionBD) -> Estudiante:
    sujeto, version = _sujeto_del_token(credenciales, "estudiante")
    estudiante = sesion.get(Estudiante, sujeto)
    if estudiante is None or estudiante.token_version != version:
        raise NO_AUTENTICADO
    return estudiante


ApoderadoActual = Annotated[Apoderado, Depends(apoderado_actual)]
EstudianteActual = Annotated[Estudiante, Depends(estudiante_actual)]
