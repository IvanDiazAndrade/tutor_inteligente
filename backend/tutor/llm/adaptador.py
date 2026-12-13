"""Adaptador LLM: única puerta hacia el proveedor (AD-4; estrategia_llm.md §3-5).

Concentra lo que el resto del sistema no debe saber del LLM:
- plantillas versionadas (RNF-M1) y parámetros por operación;
- política de datos (RNF-S3): las operaciones solo aceptan contenido matemático, así que un
  alias o un identificador no pueden llegar al proveedor ni por descuido;
- resiliencia (RNF-R3): timeout, reintentos con espera, circuit breaker y degradación;
- costo (RNF-C1): registro por llamada, alerta al 80 % y corte al 100 % del tope mensual.

Cuando el LLM no está disponible (sin clave, circuito abierto, tope alcanzado o error), cada
operación devuelve None y el orquestador usa su mensaje local (F6). La práctica nunca se corta.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutor.config import Settings, get_settings
from tutor.llm.prompts import PromptVersionado, RepositorioPrompts
from tutor.llm.proveedores import (
    ErrorProveedor,
    ErrorTimeout,
    ErrorTransitorio,
    ProveedorLLM,
    ProveedorOpenAI,
    RespuestaLLM,
    Solicitud,
)
from tutor.modelos import LlamadaLLM

log = logging.getLogger("tutor.llm")

# Lo que corre fuera de línea para llenar el banco: tiene su propio tope dentro del mensual.
OPERACIONES_GENERACION = ("generarEjercicio", "triajeEjercicio", "resolverEjercicio")
ESPERAS_REINTENTO = (0.5, 2.0)  # segundos (estrategia_llm.md §5)
# Con razonamiento, los tokens de razonamiento cuentan dentro del tope de salida.
TOKENS_CON_RAZONAMIENTO = 6000

Filtro = Callable[[str], bool]  # True si el texto puede mostrarse al estudiante


# Contextos: lo único que puede viajar al proveedor (estrategia_llm.md §4) ------------------


@dataclass(frozen=True)
class ContextoEjercicio:
    """Contenido matemático del ejercicio. Sin alias, sin ids, sin datos de la cuenta."""

    curso: int
    enunciado: str
    solucion: list[str]
    banda: str  # "Empezando" | "Practicando" | "Dominado": variable pedagógica, no personal
    racha: int = 0


@dataclass(frozen=True)
class ContextoError(ContextoEjercicio):
    respuesta_estudiante: str = ""
    causa: str | None = None  # patrón de error común detectado, si hubo
    consejo: str | None = None  # la retroalimentación del banco para ese error, ya revisada
    pistas_vistas: int = 0
    fallos: int = 0


@dataclass(frozen=True)
class ContextoPista(ContextoEjercicio):
    pista: str = ""  # pista ya verificada del banco
    numero: int = 1
    pistas_anteriores: list[str] = field(default_factory=list)
    simplificar: bool = False  # "No entiendo": misma idea, más simple, sin avanzar pasos


def _campos(contexto: type) -> set[str]:
    return {campo.name for campo in fields(contexto)}


# Lo que recibe cada plantilla, para detectar al validarlas una variable mal escrita.
VARIABLES_POR_PLANTILLA: dict[str, set[str]] = {
    "tutor-sistema": set(),
    "retroalimentacion": _campos(ContextoError),
    "pista": _campos(ContextoPista),
    "explicacion-guiada": _campos(ContextoEjercicio),
    "gen-ejercicio": {
        "curso",
        "oaTextoOficial",
        "nivel",
        "protagonista",
        "lugar",
        "maxPalabras",
        "formatoRespuesta",
        "notaFormato",
        "rangoNumerico",
        "ejemploGold",
    },
    "resolver-ejercicio": {"curso", "enunciado", "formatoRespuesta"},
    "triaje-ejercicio": {"curso", "ejercicioJson"},
}


# Salidas estructuradas -------------------------------------------------------------------


class PasosNarrados(BaseModel):
    pasos: list[str]


class SolucionLLM(BaseModel):
    """Segunda resolución independiente de un problema de fracciones (RF-D6)."""

    pasos: list[str]
    respuesta_final: str


class VeredictoTriaje(BaseModel):
    veredicto: str = Field(pattern="^(ok|dudoso)$")
    razones: list[str]


class ErrorComunLLM(BaseModel):
    respuesta: str
    causa: str
    retroalimentacion: str


class EjercicioLLM(BaseModel):
    """Esquema de modelo_dominio.md §2 que el LLM debe cumplir al generar (structured output).

    El orden de los campos es el orden en que el modelo los escribe: la solución va antes que
    la respuesta para que la respuesta salga de los pasos. Con la respuesta primero, en la
    prueba del 08-dic-2026 el modelo se comprometía con un número antes de calcular, y la
    mitad de los descartes eran "la respuesta final no es el resultado de la solución"."""

    enunciado: str
    formato_respuesta: str = Field(pattern="^(numerico|fraccion)$")
    solucion_referencia: list[str]
    respuesta_final: str
    errores_comunes: list[ErrorComunLLM]
    pistas: list[str] = Field(min_length=3, max_length=3)


# Circuit breaker -------------------------------------------------------------------------


class CircuitBreaker:
    """Tras N fallos seguidos se declara degradado por un tiempo; al vencer, reintenta."""

    def __init__(self, fallos_para_corte: int, segundos: int, reloj: Callable[[], float]):
        self.fallos_para_corte = fallos_para_corte
        self.segundos = segundos
        self._reloj = reloj
        self._fallos = 0
        self._abierto_hasta = 0.0

    def permite(self) -> bool:
        return self._reloj() >= self._abierto_hasta

    def exito(self) -> None:
        self._fallos = 0

    def fallo(self) -> None:
        self._fallos += 1
        if self._fallos >= self.fallos_para_corte:
            self._abierto_hasta = self._reloj() + self.segundos
            self._fallos = 0
            log.warning("LLM degradado por %s s tras fallos consecutivos.", self.segundos)


# Adaptador -------------------------------------------------------------------------------


class AdaptadorLLM:
    def __init__(
        self,
        proveedor: ProveedorLLM | None,
        ajustes: Settings | None = None,
        prompts: RepositorioPrompts | None = None,
        reloj: Callable[[], float] = time.monotonic,
        esperar: Callable[[float], None] = time.sleep,
    ):
        self.proveedor = proveedor
        self.ajustes = ajustes or get_settings()
        self.prompts = prompts or RepositorioPrompts(self.ajustes.prompts_dir)
        self.circuito = CircuitBreaker(
            self.ajustes.llm_fallos_para_corte, self.ajustes.llm_segundos_de_corte, reloj
        )
        self._reloj = reloj
        self._esperar = esperar

    @property
    def habilitado(self) -> bool:
        return self.proveedor is not None

    def disponible(self, bd: Session) -> bool:
        """¿Respondería ahora? Con clave, circuito cerrado y presupuesto del mes. No llama."""
        return (
            self.habilitado
            and self.circuito.permite()
            and self.gasto_del_mes(bd) < self.ajustes.llm_tope_usd
        )

    # Operaciones del tutor (estrategia_llm.md §3) ---------------------------------------
    # `aceptable` es el filtro del orquestador (no revelación, números nuevos): si rechaza el
    # texto, la llamada queda como "filtrado" y la operación devuelve None (mensaje local).

    def retroalimentacion(
        self, bd: Session, ctx: ContextoError, sesion_id=None, aceptable: Filtro | None = None
    ) -> str | None:
        r = self._llamar(
            bd,
            "generarRetroalimentacion",
            "retroalimentacion",
            vars(ctx),
            0.4,
            250,
            None,
            sesion_id,
            validar=_por_texto(aceptable),
        )
        return r.texto.strip() if r else None

    def pista(
        self, bd: Session, ctx: ContextoPista, sesion_id=None, aceptable: Filtro | None = None
    ) -> str | None:
        r = self._llamar(
            bd,
            "generarPista",
            "pista",
            vars(ctx),
            0.4,
            300,
            None,
            sesion_id,
            validar=_por_texto(aceptable),
        )
        return r.texto.strip() if r else None

    def explicacion_guiada(
        self,
        bd: Session,
        ctx: ContextoEjercicio,
        sesion_id=None,
        aceptable: Filtro | None = None,
    ) -> list[str] | None:
        def validar(r: RespuestaLLM) -> bool:
            pasos = r.datos.pasos
            # Si cambia la cantidad de pasos, se usan los originales (misma estructura verificada).
            return len(pasos) == len(ctx.solucion) and (
                aceptable is None or all(aceptable(paso) for paso in pasos)
            )

        r = self._llamar(
            bd,
            "narrarExplicacionGuiada",
            "explicacion-guiada",
            vars(ctx),
            0.3,
            500,
            PasosNarrados,
            sesion_id,
            validar=validar,
        )
        return [paso.strip() for paso in r.datos.pasos] if r else None

    # Operaciones de generación (F5): las usa el pipeline del banco (tarea 60) ----------

    def generar_ejercicio(self, bd: Session, variables: dict[str, Any]) -> EjercicioLLM | None:
        r = self._llamar(
            bd,
            "generarEjercicio",
            "gen-ejercicio",
            variables,
            0.9,
            TOKENS_CON_RAZONAMIENTO,
            EjercicioLLM,
            None,
            sistema="Responde solo con el ejercicio en el formato pedido.",
            fuera_de_linea=True,
        )
        return r.datos if r else None

    def resolver(self, bd: Session, curso: int, enunciado: str, formato: str) -> SolucionLLM | None:
        """Resuelve el enunciado sin ver la solución generada: si las dos respuestas difieren,
        el ejercicio se descarta (doble pasada en fracciones, RF-D6)."""
        r = self._llamar(
            bd,
            "resolverEjercicio",
            "resolver-ejercicio",
            {"curso": curso, "enunciado": enunciado, "formatoRespuesta": formato},
            0.0,
            TOKENS_CON_RAZONAMIENTO,
            SolucionLLM,
            None,
            sistema="Resuelve con cuidado, paso a paso. Responde solo con el JSON pedido.",
            fuera_de_linea=True,
        )
        return r.datos if r else None

    def triaje(self, bd: Session, curso: int, ejercicio_json: str) -> VeredictoTriaje | None:
        r = self._llamar(
            bd,
            "triajeEjercicio",
            "triaje-ejercicio",
            {"curso": curso, "ejercicioJson": ejercicio_json},
            0.0,
            TOKENS_CON_RAZONAMIENTO,
            VeredictoTriaje,
            None,
            sistema="Eres un revisor. Responde solo con el JSON pedido.",
            fuera_de_linea=True,
        )
        return r.datos if r else None

    # Núcleo --------------------------------------------------------------------------

    def validar_prompts(self) -> list[str]:
        """Los defectos de las plantillas, uno por línea. Vacía si todas funcionan."""
        errores = (self.prompts.error(n, v) for n, v in VARIABLES_POR_PLANTILLA.items())
        return [error for error in errores if error]

    def _preparar(
        self, plantilla: str, variables: dict[str, Any], sistema: str | None
    ) -> tuple[PromptVersionado, str] | None:
        """El prompt y las instrucciones, o None si una plantilla está mala. Se captura cualquier
        error: los prompts se editan sin tocar el código, y uno defectuoso no puede costarle al
        niño la respuesta que acaba de dar."""
        try:
            prompt = self.prompts.render(plantilla, **variables)
            return prompt, sistema or self.prompts.render("tutor-sistema").texto
        except Exception:
            log.exception("El prompt %s no se pudo preparar: se usa el mensaje local.", plantilla)
            return None

    def gasto_del_mes(self, bd: Session, operaciones: tuple[str, ...] | None = None) -> Decimal:
        """Lo gastado en el mes en curso; con `operaciones`, solo en ellas."""
        inicio = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        consulta = select(func.coalesce(func.sum(LlamadaLLM.costo_usd), 0)).where(
            LlamadaLLM.creado_en >= inicio
        )
        if operaciones is not None:
            consulta = consulta.where(LlamadaLLM.operacion.in_(operaciones))
        return Decimal(bd.scalar(consulta))

    def _costo(self, entrada: int, salida: int) -> Decimal:
        a = self.ajustes
        millon = Decimal(1_000_000)
        return (
            a.llm_precio_entrada_usd_mtok * entrada + a.llm_precio_salida_usd_mtok * salida
        ) / millon

    def _registrar(self, bd: Session, fila: LlamadaLLM) -> None:
        """Guarda la llamada y lo que anotó el filtro. Si mientras respondía el LLM se borró el
        perfil, la llamada se registra sin sesión: su costo igual cuenta para el tope."""
        bd.add(fila)
        try:
            bd.commit()
        except IntegrityError:
            bd.rollback()
            log.warning("La sesión de práctica ya no existe: la llamada se registra sin ella.")
            fila.sesion_id = None
            bd.add(fila)
            bd.commit()

    def _llamar(
        self,
        bd: Session,
        operacion: str,
        plantilla: str,
        variables: dict[str, Any],
        temperatura: float,
        max_tokens: int,
        esquema: type[BaseModel] | None,
        sesion_id,
        sistema: str | None = None,
        validar: Callable[[RespuestaLLM], bool] | None = None,
        fuera_de_linea: bool = False,
    ) -> RespuestaLLM | None:
        """Llama al proveedor sin retener una conexión a la base.

        Confirma `bd` antes de llamar y confirma el registro al terminar: quien la usa deja sus
        datos coherentes antes, y después no debe contar con volver a leerlos (el perfil pudo
        borrarse mientras tanto)."""
        if not self.habilitado:
            return None  # sin clave: modo local, nada que registrar
        a = self.ajustes
        preparado = self._preparar(plantilla, variables, sistema)
        registro = dict(
            operacion=operacion,
            modelo=a.llm_modelo,
            version_prompt=preparado[0].version if preparado else "desconocida",
            sesion_id=sesion_id,
        )
        if preparado is None:
            bd.commit()  # guarda lo de quien llama
            self._registrar(bd, LlamadaLLM(**registro, resultado="error"))
            return None
        prompt, instrucciones = preparado

        disponible = self.circuito.permite()
        gasto = self.gasto_del_mes(bd) if disponible else Decimal(0)
        sin_cupo = (
            disponible
            and fuera_de_linea
            and self.gasto_del_mes(bd, OPERACIONES_GENERACION) >= a.llm_tope_generacion_usd
        )
        bd.commit()  # guarda lo de quien llama y devuelve la conexión al pool
        if not disponible:
            self._registrar(bd, LlamadaLLM(**registro, resultado="degradado"))
            return None
        if gasto >= a.llm_tope_usd:
            self._registrar(bd, LlamadaLLM(**registro, resultado="tope"))
            log.error("Tope mensual de LLM alcanzado (US$%s): modo local.", gasto)
            return None
        if sin_cupo:
            self._registrar(bd, LlamadaLLM(**registro, resultado="tope"))
            log.warning(
                "La generación llegó a su tope mensual (US$%s): el resto es para los niños.",
                a.llm_tope_generacion_usd,
            )
            return None
        if gasto >= a.llm_tope_usd * a.llm_alerta_fraccion:
            log.warning(
                "Gasto de LLM al %s%% del tope mensual.", round(gasto / a.llm_tope_usd * 100)
            )

        solicitud = Solicitud(
            modelo=a.llm_modelo,
            instrucciones=instrucciones,
            entrada=prompt.texto,
            temperatura=temperatura if a.llm_usar_temperatura else None,
            max_tokens=max_tokens,
            timeout=a.llm_timeout_fuera_de_linea if fuera_de_linea else a.llm_timeout_segundos,
            esquema=esquema,
            razonamiento=(a.llm_razonamiento_fuera_de_linea or None) if fuera_de_linea else None,
        )

        def fila(resultado: str, inicio: float, uso: RespuestaLLM | ErrorProveedor) -> LlamadaLLM:
            return LlamadaLLM(
                **registro,
                resultado=resultado,
                latencia_ms=int((time.monotonic() - inicio) * 1000),
                tokens_entrada=uso.tokens_entrada,
                tokens_salida=uso.tokens_salida,
                costo_usd=self._costo(uso.tokens_entrada, uso.tokens_salida),
            )

        # Se registra cada intento, no solo el último: todos pueden costar (RNF-C1).
        limite = None if fuera_de_linea else self._reloj() + a.llm_presupuesto_segundos
        for intento in range(a.llm_reintentos + 1):
            if limite is not None:
                queda = limite - self._reloj()
                solicitud = replace(solicitud, timeout=min(a.llm_timeout_segundos, queda))
            inicio = time.monotonic()
            try:
                respuesta = self.proveedor.completar(solicitud)
            except ErrorProveedor as e:
                resultado = "timeout" if isinstance(e, ErrorTimeout) else "error"
                self._registrar(bd, fila(resultado, inicio, e))
                if not isinstance(e, ErrorTransitorio):
                    log.error("LLM %s falló sin reintento: %s", operacion, e)
                    break
                log.warning("LLM %s falló (intento %s): %s", operacion, intento + 1, e)
                if intento == a.llm_reintentos:
                    break
                espera = ESPERAS_REINTENTO[min(intento, len(ESPERAS_REINTENTO) - 1)]
                if limite is not None and (
                    limite - self._reloj() - espera < a.llm_minimo_para_reintentar
                ):
                    break  # no alcanza: mejor el mensaje local que hacer esperar más al niño
                self._esperar(espera)
            else:
                self.circuito.exito()  # respondió; que el filtro rechace no es una falla
                filtrada = validar is not None and not validar(respuesta)
                self._registrar(bd, fila("filtrado" if filtrada else "ok", inicio, respuesta))
                return None if filtrada else respuesta
        self.circuito.fallo()  # una por operación, no por intento
        return None


def _por_texto(aceptable: "Filtro | None") -> Callable[[RespuestaLLM], bool] | None:
    return None if aceptable is None else (lambda r: bool(r.texto.strip()) and aceptable(r.texto))


@lru_cache
def get_adaptador() -> AdaptadorLLM:
    """Un adaptador por proceso (el circuit breaker vive en memoria). Sin clave, sin proveedor."""
    ajustes = get_settings()
    clave = ajustes.openai_api_key.get_secret_value()
    return AdaptadorLLM(ProveedorOpenAI(clave) if clave else None, ajustes)
