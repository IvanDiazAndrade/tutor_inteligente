"""Proveedores de LLM detrás de una interfaz propia (AD-4, RNF-M3).

El adaptador solo conoce `ProveedorLLM`: cambiar de OpenAI a otro proveedor (p. ej. Gemini
Flash-Lite, estrategia_llm.md §2) es escribir otra clase con el mismo método `completar`.
`ProveedorSimulado` responde sin red: lo usan las pruebas y la CI, que nunca gastan tokens.
"""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError


@dataclass(frozen=True)
class Solicitud:
    modelo: str
    instrucciones: str  # system prompt
    entrada: str  # prompt de la operación
    temperatura: float | None
    max_tokens: int
    timeout: float
    esquema: type[BaseModel] | None = None  # structured output
    # Esfuerzo de razonamiento ("low", ...) o None para no razonar. Solo en el pipeline de
    # generación, que corre fuera de línea: en el chat con el niño importa la latencia.
    razonamiento: str | None = None


@dataclass(frozen=True)
class RespuestaLLM:
    texto: str
    datos: BaseModel | None
    tokens_entrada: int
    tokens_salida: int


class ErrorProveedor(Exception):
    """Falla de una llamada. Lleva los tokens porque una respuesta inservible igual se cobra."""

    def __init__(self, mensaje: str = "", tokens_entrada: int = 0, tokens_salida: int = 0):
        super().__init__(mensaje)
        self.tokens_entrada = tokens_entrada
        self.tokens_salida = tokens_salida


class ErrorTransitorio(ErrorProveedor):
    """Sin conexión, límite de tasa (429) o error del servidor (5xx): vale la pena reintentar."""


class ErrorTimeout(ErrorTransitorio):
    """Se agotó el tiempo de espera. Si OpenAI alcanzó a cobrarla, no hay cómo saberlo."""


class ErrorPermanente(ErrorProveedor):
    """Clave inválida, solicitud mal formada, o salida cortada o que no cumple el esquema: no se
    reintenta."""


class ProveedorLLM(Protocol):
    nombre: str

    def completar(self, solicitud: Solicitud) -> RespuestaLLM: ...


class ProveedorOpenAI:
    """OpenAI con la Responses API. `store=False`: OpenAI no guarda la conversación."""

    nombre = "openai"

    def __init__(self, api_key: str, cliente_http: Any = None):
        """`cliente_http`: un httpx2.Client propio; las pruebas pasan uno sin red."""
        import openai  # importación diferida: sin clave no se necesita

        self._openai = openai
        # Los reintentos los maneja el adaptador (política propia, estrategia_llm.md §5).
        self._cliente = openai.OpenAI(api_key=api_key, max_retries=0, http_client=cliente_http)

    def completar(self, solicitud: Solicitud) -> RespuestaLLM:
        o = self._openai
        parametros: dict[str, Any] = {
            "model": solicitud.modelo,
            "instructions": solicitud.instrucciones,
            "input": solicitud.entrada,
            "max_output_tokens": solicitud.max_tokens,
            "store": False,
            "timeout": solicitud.timeout,
        }
        if solicitud.razonamiento is not None:
            parametros["reasoning"] = {"effort": solicitud.razonamiento}
        elif solicitud.temperatura is not None:  # con razonamiento no se acepta temperatura
            parametros["temperature"] = solicitud.temperatura
        esquema = solicitud.esquema
        if esquema is not None:
            # No se usa responses.parse: valida antes de entregar el consumo, así que una salida
            # inválida se perdía sin registrar lo que costó.
            parametros["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": esquema.__name__,
                    "strict": True,
                    "schema": o.pydantic_function_tool(esquema)["function"]["parameters"],
                }
            }
        try:
            respuesta = self._cliente.responses.create(**parametros)
        except o.APITimeoutError as e:  # antes que APIConnectionError, que la incluye
            raise ErrorTimeout(str(e)) from e
        except (o.APIConnectionError, o.RateLimitError, o.InternalServerError) as e:
            raise ErrorTransitorio(str(e)) from e
        except o.OpenAIError as e:
            raise ErrorPermanente(str(e)) from e
        except ValueError as e:
            raise ErrorPermanente("La respuesta no es un JSON válido.") from e

        # Un intermediario puede responder 200 con una página web: el SDK la entrega como texto.
        estado = getattr(respuesta, "status", None)
        uso = getattr(respuesta, "usage", None)
        tokens = dict(
            tokens_entrada=uso.input_tokens if uso else 0,
            tokens_salida=uso.output_tokens if uso else 0,
        )
        if estado != "completed":  # "incomplete": llegó al máximo de tokens y quedó a medias
            raise ErrorPermanente(f"La respuesta no llegó completa (estado: {estado}).", **tokens)
        texto = respuesta.output_text
        datos = None
        if esquema is not None:
            try:
                datos = esquema.model_validate_json(texto)
            except ValidationError:
                # Sin encadenar el error de Pydantic: repite la salida del modelo.
                raise ErrorPermanente(
                    f"La salida no cumple el esquema {esquema.__name__}.", **tokens
                ) from None
        return RespuestaLLM(texto=texto, datos=datos, **tokens)


class ProveedorSimulado:
    """Devuelve respuestas preparadas en orden, o las calcula con una función.

    Cada elemento puede ser un texto, un modelo Pydantic (salida estructurada) o una
    excepción, que se lanza en vez de responder (para simular fallas).
    """

    nombre = "simulado"

    def __init__(
        self,
        respuestas: list[str | BaseModel | Exception] | None = None,
        funcion: Callable[[Solicitud], str | BaseModel] | None = None,
    ):
        self._cola = deque(respuestas or [])
        self._funcion = funcion
        self.solicitudes: list[Solicitud] = []

    def completar(self, solicitud: Solicitud) -> RespuestaLLM:
        self.solicitudes.append(solicitud)
        if self._cola:
            salida = self._cola.popleft()
        elif self._funcion:
            salida = self._funcion(solicitud)
        else:
            raise ErrorTransitorio("El simulador no tiene más respuestas preparadas.")
        if isinstance(salida, Exception):
            raise salida
        datos = salida if isinstance(salida, BaseModel) else None
        texto = salida.model_dump_json() if datos else str(salida)
        return RespuestaLLM(
            texto=texto,
            datos=datos,
            tokens_entrada=len(solicitud.instrucciones + solicitud.entrada) // 4,
            tokens_salida=len(texto) // 4,
        )
