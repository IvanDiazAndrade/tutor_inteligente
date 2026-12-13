"""Reglas del modelo del estudiante que se muestran al usuario (modelo_estudiante.md §5 y §6).

Funciones puras, sin base de datos: banda del índice, estrellas, marca "para repasar" y
unidad sugerida. La app las recibe ya calculadas: no las replica. Los umbrales son los mismos
que mueven el nivel (motor.py) y viven en la configuración.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal, Protocol

from tutor.config import get_settings

Banda = Literal["Empezando", "Practicando", "Dominado"]


class UnidadCatalogo(Protocol):
    id: str
    curso: int
    orden: int


@dataclass(frozen=True)
class EstadoDominio:
    indice: Decimal
    fecha_ultimo_intento: datetime | None
    intentos: int


def banda(indice: Decimal, intentos: int) -> Banda:
    """ "Dominado" pide además un mínimo de intentos: los primeros pesan tanto que dos aciertos
    ya pasan el umbral, y eso puede ser suerte."""
    a = get_settings()
    if indice < a.motor_umbral_bajar:
        return "Empezando"
    if indice < a.motor_umbral_subir or intentos < a.motor_min_intentos_dominado:
        return "Practicando"
    return "Dominado"


def estrellas(dominio: EstadoDominio | None) -> int:
    """0 si la unidad no se ha iniciado; luego una estrella por banda (§6)."""
    if dominio is None:
        return 0
    return {"Empezando": 1, "Practicando": 2, "Dominado": 3}[
        banda(dominio.indice, dominio.intentos)
    ]


def para_repasar(dominio: EstadoDominio | None, ahora: datetime) -> bool:
    """21 días sin intentos en una unidad con avance real (índice ≥ 0,4), §5."""
    a = get_settings()
    if (
        dominio is None
        or dominio.fecha_ultimo_intento is None
        or dominio.indice < a.motor_umbral_bajar
    ):
        return False
    return ahora - dominio.fecha_ultimo_intento > timedelta(days=a.dias_para_repasar)


def unidad_sugerida[U: UnidadCatalogo](
    unidades: Sequence[U], dominios: Mapping[str, EstadoDominio], ahora: datetime, curso: int
) -> U | None:
    """Prioridad de §5: 1) la "para repasar" más antigua; 2) la iniciada con menor índice
    (< 0,6); 3) la siguiente no iniciada según el orden del catálogo de su curso."""
    a_repasar = [u for u in unidades if para_repasar(dominios.get(u.id), ahora)]
    if a_repasar:
        return min(a_repasar, key=lambda u: dominios[u.id].fecha_ultimo_intento)

    umbral = get_settings().umbral_sugerencia
    debiles = [u for u in unidades if u.id in dominios and dominios[u.id].indice < umbral]
    if debiles:
        return min(debiles, key=lambda u: dominios[u.id].indice)

    no_iniciadas = [u for u in unidades if u.curso == curso and u.id not in dominios]
    return min(no_iniciadas, key=lambda u: u.orden, default=None)
