"""Escritura segura de los archivos que guardan trabajo de personas (aprobados.py, planilla.py).

Un comando no puede borrar en silencio lo que alguien ya revisó: se compara lo que hay con lo
que se va a escribir y, si se perdería algo, no se toca el archivo salvo que se pida con
`--forzar`.
"""

from collections.abc import Callable
from pathlib import Path

import yaml

SIN_FORZAR = "No se cambió nada. Usa otro nombre de archivo, o --forzar para reemplazarlo."


def _filas(ruta: Path, clave: str) -> list[dict]:
    try:
        filas = yaml.safe_load(ruta.read_text(encoding="utf-8"))[clave] or []
        return [f for f in filas if f["id"]]
    except (yaml.YAMLError, UnicodeDecodeError, TypeError, KeyError) as error:
        raise ValueError(f"{ruta} ya existe y no se puede leer. {SIN_FORZAR}") from error


def escribir_sin_perder(
    ruta: Path,
    encabezado: str,
    clave: str,
    filas: list[dict],
    forzar: bool = False,
    se_pierde: Callable[[dict, dict], bool] = lambda anterior, nueva: False,
) -> None:
    """Escribe `filas` bajo `clave`. Lanza ValueError si el archivo ya tiene alguna que falta en
    las nuevas (se compara por id), o si `se_pierde(anterior, nueva)`."""
    if ruta.exists() and not forzar:
        nuevas = {f["id"]: f for f in filas}
        perdidas = [
            str(f["id"])[:8]
            for f in _filas(ruta, clave)
            if f["id"] not in nuevas or se_pierde(f, nuevas[f["id"]])
        ]
        if perdidas:
            muestra = ", ".join(perdidas[:5]) + (", …" if len(perdidas) > 5 else "")
            cuantos = "1 problema" if len(perdidas) == 1 else f"{len(perdidas)} problemas"
            raise ValueError(f"Se perdería lo guardado de {cuantos} ({muestra}). {SIN_FORZAR}")
    cuerpo = yaml.safe_dump({clave: filas}, allow_unicode=True, sort_keys=False, width=100)
    # En dos pasos: si algo falla a mitad de camino, el archivo anterior sigue entero.
    temporal = ruta.with_name(ruta.name + ".tmp")
    try:
        temporal.write_text(encabezado + "\n" + cuerpo, encoding="utf-8")
        temporal.replace(ruta)
    finally:
        temporal.unlink(missing_ok=True)
