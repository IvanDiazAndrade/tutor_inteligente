"""Rutas del apoderado: perfiles de sus estudiantes (CU-9; RF-A1, A4, A5, A6) y panel (CU-10).

Una cuenta puede tener hasta `max_estudiantes` estudiantes (RF-A1, actualización 23-nov-2026:
hermanos que comparten el teléfono). Cada uno entra con su propio PIN (RF-A3).
"""

import uuid

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import delete, func, select

from tutor import dashboard
from tutor.config import get_settings
from tutor.esquemas import (
    BorrarCuenta,
    EstudianteCambios,
    EstudianteNuevo,
    PanelApoderado,
    PerfilEstudiante,
)
from tutor.limites import limitar_ingreso
from tutor.modelos import Apoderado, Estudiante
from tutor.seguridad import ApoderadoActual, SesionBD, hashear, verificar

router = APIRouter(prefix="/apoderado", tags=["apoderado"])


def _suyo(apoderado: Apoderado, estudiante_id: uuid.UUID) -> Estudiante:
    """Uno de los estudiantes de la cuenta. Un id ajeno responde igual que uno inexistente."""
    for estudiante in apoderado.estudiantes:
        if estudiante.id == estudiante_id:
            return estudiante
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Estudiante no encontrado.")


@router.get("/estudiantes", response_model=list[PerfilEstudiante])
def listar_estudiantes(apoderado: ApoderadoActual) -> list[Estudiante]:
    """Los estudiantes de la cuenta, en el orden en que se crearon (vacío si no hay)."""
    return apoderado.estudiantes


@router.post("/estudiantes", status_code=status.HTTP_201_CREATED, response_model=PerfilEstudiante)
def crear_estudiante(
    datos: EstudianteNuevo, apoderado: ApoderadoActual, sesion: SesionBD
) -> Estudiante:
    maximo = get_settings().max_estudiantes
    pin_hash = hashear(datos.pin)  # antes de reservar la cuenta: tarda
    # Se reserva la cuenta y recién entonces se cuenta: dos altas a la vez no pasan el máximo.
    sesion.refresh(apoderado, with_for_update={"key_share": True})
    actuales = select(func.count()).where(Estudiante.apoderado_id == apoderado.id)
    if sesion.scalar(actuales) >= maximo:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"La cuenta ya tiene {maximo} estudiantes, el máximo."
        )
    estudiante = Estudiante(
        apoderado=apoderado, alias=datos.alias, curso=datos.curso, pin_hash=pin_hash
    )
    sesion.add(estudiante)
    sesion.commit()
    return estudiante


@router.patch("/estudiantes/{estudiante_id}", response_model=PerfilEstudiante)
def editar_estudiante(
    estudiante_id: uuid.UUID,
    cambios: EstudianteCambios,
    apoderado: ApoderadoActual,
    sesion: SesionBD,
) -> Estudiante:
    estudiante = _suyo(apoderado, estudiante_id)
    if cambios.pin is not None:
        pin_hash = hashear(cambios.pin)
        # Se vuelve a leer, ya reservado, para borrar también un bloqueo recién ocurrido. Va
        # antes que los demás cambios porque refresh descarta lo que no se ha guardado.
        sesion.refresh(estudiante, with_for_update={"key_share": True})
        estudiante.pin_hash = pin_hash
        estudiante.token_version += 1  # cierra las sesiones abiertas con el PIN anterior
        estudiante.pin_fallos = 0
        estudiante.pin_bloqueos = 0
        estudiante.bloqueado_hasta = None
    if cambios.alias is not None:
        estudiante.alias = cambios.alias
    if cambios.curso is not None:
        # El historial (intentos, dominio por OA) se conserva al cambiar de curso (RF-A4).
        estudiante.curso = cambios.curso
    sesion.commit()
    return estudiante


@router.delete("/estudiantes/{estudiante_id}", status_code=status.HTTP_204_NO_CONTENT)
def borrar_estudiante(
    estudiante_id: uuid.UUID, apoderado: ApoderadoActual, sesion: SesionBD
) -> None:
    """Borra el perfil y todo su historial (intentos, dominio por OA, logros), sin vuelta atrás.

    Las tablas hijas tienen ON DELETE CASCADE. Libera el cupo para otro estudiante (RF-A1).
    """
    estudiante = _suyo(apoderado, estudiante_id)
    apoderado.estudiantes.remove(estudiante)
    sesion.delete(estudiante)
    sesion.commit()


@router.delete("/cuenta", status_code=status.HTTP_204_NO_CONTENT)
def borrar_cuenta(
    datos: BorrarCuenta, apoderado: ApoderadoActual, sesion: SesionBD, peticion: Request
) -> None:
    """Borra la cuenta, sus estudiantes y todo su historial, sin vuelta atrás (Ley 21.719).

    Pide la contraseña aunque haya sesión: el teléfono puede estar en manos del niño. Responde
    403 y no 401, que para la app significa "la sesión venció".
    """
    limitar_ingreso(peticion, apoderado.email)
    if not verificar(datos.contrasena, apoderado.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "La contraseña no es correcta.")
    # Con una sentencia y no con sesion.delete: las tablas hijas se borran por ON DELETE CASCADE.
    sesion.execute(delete(Apoderado).where(Apoderado.id == apoderado.id))
    sesion.commit()


@router.get("/estudiantes/{estudiante_id}/dashboard", response_model=PanelApoderado)
def ver_dashboard(
    estudiante_id: uuid.UUID, apoderado: ApoderadoActual, sesion: SesionBD
) -> PanelApoderado:
    """Panel de progreso de un estudiante (CU-10, F4): agregación determinista, sin LLM."""
    return dashboard.panel(sesion, _suyo(apoderado, estudiante_id))
