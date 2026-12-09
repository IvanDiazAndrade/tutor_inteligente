"""Carga del conjunto de referencia (gold standard) a la base de datos (modelo_dominio.md §7).

Los ejercicios se escriben en datos/conjunto_referencia.yaml y el equipo los revisa a mano: el
que pone su nombre en `revisado_por` los aprueba. Este comando los lleva a la tabla `ejercicio`
con fuente = 'gold', donde nunca entran en la rotación de los estudiantes:

    python -m tutor.dominio.gold estado                 # cuáles están revisados y cuáles no
    python -m tutor.dominio.gold cargar                 # carga los revisados
    python -m tutor.dominio.gold cargar --borradores    # también los few-shot sin revisar

- Los `fewshot` viajan como ejemplo en el prompt de generación del mismo OA (verbales.py).
- Los `validacion` nunca aparecen en un prompt: contra ellos se mide la corrección (RNF-P1).

`--borradores` sirve para un lote de prueba antes de la revisión: carga los few-shot sin revisar
en estado `borrador` (los de validación sin revisar no se cargan nunca). Lo que el LLM genere
con ellos igual pasa por la revisión humana (revision.py). Cargar de nuevo actualiza cada
ejercicio según su id del archivo, que queda en `lote_generacion`.
"""

import argparse
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutor.modelos import Ejercicio

RUTA_POR_DEFECTO = Path(__file__).resolve().parents[2] / "datos" / "conjunto_referencia.yaml"


class ErrorComunGold(BaseModel):
    respuesta: str
    causa: str
    retroalimentacion: str


class EjercicioGold(BaseModel):
    id: str = Field(pattern=r"^G-[4-6]B-OA\d{1,2}-\d+$")
    unidad_id: str = Field(pattern=r"^[4-6]B-OA\d{1,2}$")
    nivel: int = Field(ge=1, le=3)
    uso_gold: Literal["fewshot", "validacion"]
    enunciado: str = Field(min_length=1)
    formato_respuesta: Literal["numerico", "fraccion", "ordenar", "comparar"]
    respuesta_final: str = Field(min_length=1)
    regla_validacion: dict = Field(default_factory=dict)
    solucion_referencia: list[str] = Field(min_length=1)
    errores_comunes: list[ErrorComunGold] = Field(default_factory=list)
    pistas: list[str] = Field(default_factory=list)
    revisado_por: str | None = None


def leer_gold(ruta: Path = RUTA_POR_DEFECTO) -> list[EjercicioGold]:
    """Los ejercicios del archivo. Falla si alguno es inválido o si se repite un id."""
    datos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    ejercicios = [EjercicioGold.model_validate(x) for x in datos["ejercicios"]]
    repetidos = [i for i, n in Counter(e.id for e in ejercicios).items() if n > 1]
    if repetidos:
        raise ValueError(f"Ids repetidos en el conjunto de referencia: {', '.join(repetidos)}.")
    return ejercicios


def cargar_gold(
    sesion: Session, ejercicios: list[EjercicioGold], borradores: bool = False
) -> Counter:
    """Crea o actualiza los ejercicios gold. Devuelve cuántos quedaron de cada tipo."""
    cuenta: Counter = Counter()
    existentes = {
        e.lote_generacion: e
        for e in sesion.scalars(select(Ejercicio).where(Ejercicio.fuente == "gold"))
    }
    for g in ejercicios:
        revisado = bool(g.revisado_por and g.revisado_por.strip())
        if not revisado and not (borradores and g.uso_gold == "fewshot"):
            cuenta["omitidos (sin revisar)"] += 1
            continue
        fila = existentes.get(g.id) or Ejercicio(fuente="gold", lote_generacion=g.id)
        if fila.id is None:
            sesion.add(fila)
        fila.unidad_id, fila.nivel, fila.uso_gold = g.unidad_id, g.nivel, g.uso_gold
        fila.enunciado = g.enunciado
        fila.formato_respuesta, fila.respuesta_final = g.formato_respuesta, g.respuesta_final
        fila.regla_validacion = g.regla_validacion
        fila.solucion_referencia = list(g.solucion_referencia)
        fila.errores_comunes = [e.model_dump() for e in g.errores_comunes]
        fila.pistas = list(g.pistas)
        if revisado:
            if fila.revisado_por != g.revisado_por or fila.estado != "activo":
                fila.revisado_en = datetime.now(UTC)
            fila.estado, fila.revisado_por = "activo", g.revisado_por.strip()
            cuenta[f"{g.uso_gold} revisados"] += 1
        else:
            fila.estado, fila.revisado_por, fila.revisado_en = "borrador", None, None
            cuenta["fewshot en borrador"] += 1
    sesion.commit()
    return cuenta


def main(argumentos: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    analizador = argparse.ArgumentParser(prog="python -m tutor.dominio.gold")
    ordenes = analizador.add_subparsers(dest="orden", required=True)
    ordenes.add_parser("estado", help="muestra cuáles están revisados")
    cargar = ordenes.add_parser("cargar", help="carga los revisados en la base de datos")
    cargar.add_argument(
        "--borradores", action="store_true", help="también los few-shot sin revisar"
    )
    for orden in (cargar, ordenes.choices["estado"]):
        orden.add_argument("--archivo", type=Path, default=RUTA_POR_DEFECTO)
    args = analizador.parse_args(argumentos)

    ejercicios = leer_gold(args.archivo)
    if args.orden == "estado":
        for g in ejercicios:
            marca = f"revisado por {g.revisado_por}" if g.revisado_por else "SIN REVISAR"
            print(f"{g.id:<14} {g.uso_gold:<10} N{g.nivel}  {marca}")
        revisados = sum(1 for g in ejercicios if g.revisado_por)
        print(f"\n{revisados} de {len(ejercicios)} revisados.")
        return

    from tutor.db import SessionLocal  # aquí y no arriba: las pruebas usan su propia sesión

    with SessionLocal() as sesion:
        cuenta = cargar_gold(sesion, ejercicios, args.borradores)
    for tipo, n in sorted(cuenta.items()):
        print(f"{tipo}: {n}")


if __name__ == "__main__":
    main()
