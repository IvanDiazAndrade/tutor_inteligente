"""Contratos de la API (Pydantic). En JSON los campos van en camelCase, como en
docs/diagramas_secuencia.md §1; la app genera sus tipos desde el OpenAPI de FastAPI.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)
from pydantic.alias_generators import to_camel

from tutor.seguridad import MAX_BYTES_BCRYPT


class Esquema(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class Salud(BaseModel):
    """GET /salud. Sin camelCase: la app ya lee `base_datos`."""

    estado: str
    version: str
    base_datos: Literal["ok", "sin conexión"]
    llm: Literal["activo", "sin clave"]
    ultima_reposicion: str | None  # la última que terminó bien (ISO 8601, UTC)


class Listo(BaseModel):
    listo: bool


def _cabe_en_bcrypt(valor: str) -> str:
    if len(valor.encode()) > MAX_BYTES_BCRYPT:
        raise ValueError(f"no puede superar {MAX_BYTES_BCRYPT} bytes")
    return valor


Correo = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]
Contrasena = Annotated[str, Field(min_length=8), AfterValidator(_cabe_en_bcrypt)]
Pin = Annotated[str, Field(pattern=r"^\d{4}$")]  # PIN corto definido por el apoderado (RF-A3)
Alias = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
Curso = Annotated[int, Field(ge=4, le=6)]


# Autenticación ---------------------------------------------------------------------------


class RegistroApoderado(Esquema):
    email: Correo
    contrasena: Contrasena


class IngresoApoderado(Esquema):
    email: Correo
    contrasena: str


class BorrarCuenta(Esquema):
    contrasena: str


class IngresoEstudiante(Esquema):
    estudiante_id: uuid.UUID
    pin: Pin


class Token(Esquema):
    token: str
    rol: Literal["apoderado", "estudiante"]


class ApoderadoCreado(Esquema):
    id: uuid.UUID
    email: str


# Perfil del estudiante (CU-9) ------------------------------------------------------------


class EstudianteNuevo(Esquema):
    """Solo datos mínimos: alias y curso (RF-A5, RNF-S2)."""

    alias: Alias
    curso: Curso
    pin: Pin


class EstudianteCambios(Esquema):
    alias: Alias | None = None
    curso: Curso | None = None  # promover de curso conserva el historial (RF-A4)
    pin: Pin | None = None


class PerfilEstudiante(Esquema):
    """Lo que la app guarda para mostrar el perfil en la pantalla de acceso."""

    id: uuid.UUID
    alias: str
    curso: int
    puntaje_total: int


# Unidades y sesiones (CU-2) --------------------------------------------------------------


class UnidadEstudiante(Esquema):
    id: str
    curso: int
    descripcion: str
    estrellas: int = Field(ge=0, le=3)
    etiqueta: Literal["dominada", "repasar", "nueva"] | None
    sugerida: bool
    con_ejercicios: bool  # False si todavía no hay ejercicios activos para practicarla


class ParteLeccion(Esquema):
    titulo: str
    explicacion: str
    practica: str


class LeccionEstudiante(Esquema):
    """Lección breve de una unidad (RF-D9). numero = orden de la unidad dentro de su curso."""

    unidad_id: str
    curso: int
    numero: int
    titulo: str
    resumen: str
    partes: list[ParteLeccion]


class LogroUnidad(Esquema):
    """Una unidad iniciada, como la ve el estudiante en "Mis logros" (CU-6)."""

    id: str
    curso: int
    descripcion: str
    estrellas: int = Field(ge=1, le=3)
    nivel: int = Field(ge=1, le=3)
    insignia: bool  # la unidad está dominada (CU-5)


class ProgresoEstudiante(Esquema):
    """Solo progreso personal: sin rankings ni comparación con otros (RF-G3, G4)."""

    alias: str
    puntos_total: int
    puntos_semana: int
    mejor_semana_anterior: int  # la marca personal a superar (0 si es la primera semana)
    ejercicios_resueltos: int
    insignias: int
    mensaje: str
    unidades: list[LogroUnidad]


class SesionPractica(Esquema):
    id: uuid.UUID
    inicio: datetime
    fin: datetime | None


# Ejercicios (CU-3, CU-4, CU-11, CU-13) ----------------------------------------------------


class EjercicioParaEstudiante(Esquema):
    """Lo único que viaja a la app: sin respuesta final ni solución (RF-D3, AD-1)."""

    servido_id: uuid.UUID
    unidad_id: str
    unidad_descripcion: str
    nivel: int
    enunciado: str
    representacion: dict | None
    formato_respuesta: Literal["numerico", "fraccion", "ordenar", "comparar"]
    # Ordenar: los valores en el orden en que se muestran (desordenados). Comparar: los dos
    # valores, izquierdo y derecho. Nunca traen la respuesta.
    valores: list[str] | None = None
    # Fracción: la app muestra además una casilla para la parte entera (número mixto).
    entrada_mixta: bool = False
    pistas_restantes: int


def _tiempo_posible(valor: object) -> object:
    """Entre 0 y un día. Un ejercicio abierto desde ayer, o un teléfono al que le cambiaron la
    hora, no es motivo para rechazar la respuesta del niño."""
    return min(max(valor, 0), 24 * 60 * 60) if isinstance(valor, int) else valor


class RespuestaEstudiante(Esquema):
    respuesta: str = Field(min_length=1, max_length=100)
    tiempo_segundos: Annotated[int, BeforeValidator(_tiempo_posible)]


class RespuestaTutor(Esquema):
    resultado: Literal["correcta", "incorrecta", "formato_invalido"]
    mensaje: str
    puntos: int
    pistas_restantes: int
    ofrece_resolver_juntos: bool
    cambio_nivel: Literal["sube", "baja"] | None
    insignia: str | None = None  # la unidad que se acaba de dominar (CU-5)
    degradado: bool  # el LLM no está disponible: el tutor responde con sus textos locales


# En las ayudas, `degradado` tiene un valor por defecto porque las guardadas para reintentos
# (idempotencia.py) antes de agregarlo no lo traen.


class PistaTutor(Esquema):
    numero: int
    mensaje: str
    pistas_restantes: int
    degradado: bool = False


class Mensaje(Esquema):
    """Respuesta a "No entiendo"."""

    mensaje: str
    degradado: bool = False


class ExplicacionGuiada(Esquema):
    pasos: list[str]
    analogo: EjercicioParaEstudiante | None
    degradado: bool = False


# Panel del apoderado (F4) ------------------------------------------------------------------


class ResumenSemana(Esquema):
    ejercicios: int  # ejercicios distintos que respondió
    respuestas: int
    correctas: int
    minutos_por_dia: list[int] = Field(min_length=7, max_length=7)  # lunes a domingo


class MedidorUnidad(Esquema):
    unidad_id: str
    descripcion: str  # descripción ciudadana del OA (RF-DA2)
    indice: float
    banda: Literal["Empezando", "Practicando", "Dominado"]
    comentario: str
    necesita_apoyo: bool  # unidad con más errores o pistas (RF-DA3)


class PanelApoderado(Esquema):
    alias: str
    curso: int
    esta_semana: ResumenSemana
    semana_pasada: ResumenSemana
    medidores: list[MedidorUnidad]
    sugerencia: str | None
