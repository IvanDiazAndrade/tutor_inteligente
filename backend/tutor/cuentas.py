"""Contraseña olvidada: la restablece el equipo, a pedido del apoderado.

    python -m tutor.cuentas restablecer correo@ejemplo.cl

Pide la contraseña nueva dos veces, sin mostrarla. Hacerlo por correo exigiría contratar un
servicio de envío. Antes de usarlo, el equipo confirma que quien lo pide es el dueño de la cuenta.
"""

import argparse
import getpass
import sys

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutor.esquemas import Contrasena
from tutor.modelos import Apoderado
from tutor.seguridad import hashear


def restablecer(sesion: Session, correo: str, contrasena: str) -> None:
    """Cambia la contraseña y cierra las sesiones abiertas del apoderado."""
    try:
        TypeAdapter(Contrasena).validate_python(contrasena)
    except ValidationError as error:
        raise ValueError("La contraseña debe tener entre 8 caracteres y 72 bytes.") from error
    apoderado = sesion.scalar(
        select(Apoderado).where(Apoderado.email == correo.strip()).with_for_update()
    )
    if apoderado is None:
        raise ValueError(f"No hay una cuenta con el correo {correo}.")
    apoderado.password_hash = hashear(contrasena)
    apoderado.token_version += 1
    sesion.commit()


def main(argumentos: list[str] | None = None) -> None:
    lector = argparse.ArgumentParser(prog="python -m tutor.cuentas")
    ordenes = lector.add_subparsers(dest="orden", required=True)
    orden = ordenes.add_parser("restablecer", help="cambiar la contraseña de un apoderado")
    orden.add_argument("correo")
    args = lector.parse_args(argumentos)

    contrasena = getpass.getpass("Contraseña nueva: ")
    if getpass.getpass("Repítela: ") != contrasena:
        print("Las contraseñas no coinciden: no se cambió nada.")
        sys.exit(1)

    from tutor.db import SessionLocal  # aquí y no arriba: las pruebas usan su propia sesión

    with SessionLocal() as sesion:
        try:
            restablecer(sesion, args.correo, contrasena)
        except ValueError as error:
            print(error)
            sys.exit(1)
    print("Contraseña cambiada. Las sesiones abiertas de esa cuenta se cerraron.")


if __name__ == "__main__":
    main()
