"""Cliente real de OpenAI sobre una red simulada: qué envía y cómo interpreta cada respuesta.

Nunca sale a internet: el transporte de httpx2 (el cliente HTTP que usa openai) es un doble.
"""

import json

import httpx2
import pytest

from tutor.llm.adaptador import EjercicioLLM, PasosNarrados
from tutor.llm.proveedores import (
    ErrorPermanente,
    ErrorTimeout,
    ErrorTransitorio,
    ProveedorOpenAI,
    Solicitud,
)


def cuerpo_openai(texto: str, estado: str = "completed", tokens_salida: int = 400) -> dict:
    """Respuesta de la Responses API con lo mínimo que exige el SDK."""
    mensaje = {
        "type": "message",
        "id": "msg_1",
        "role": "assistant",
        "status": estado,
        "content": [{"type": "output_text", "text": texto, "annotations": []}],
    }
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 1,
        "model": "m",
        "status": estado,
        "output": [mensaje],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": {
            "input_tokens": 100,
            "output_tokens": tokens_salida,
            "total_tokens": 100 + tokens_salida,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }


def proveedor_con(responder) -> tuple[ProveedorOpenAI, list[httpx2.Request]]:
    """`responder` recibe la petición y devuelve un httpx2.Response o lanza un error de red."""
    peticiones = []

    def transporte(peticion: httpx2.Request) -> httpx2.Response:
        peticiones.append(peticion)
        return responder(peticion)

    cliente = httpx2.Client(transport=httpx2.MockTransport(transporte))
    return ProveedorOpenAI("clave-de-prueba", cliente_http=cliente), peticiones


def _solicitud(esquema=None, **cambios) -> Solicitud:
    datos = dict(
        modelo="modelo-x",
        instrucciones="Eres un tutor.",
        entrada="Explica.",
        temperatura=0.4,
        max_tokens=120,
        timeout=5.0,
        esquema=esquema,
    )
    return Solicitud(**(datos | cambios))


def _completar(respuesta, esquema=None):
    proveedor, _ = proveedor_con(lambda _: respuesta)
    return proveedor.completar(_solicitud(esquema))


# Lo que se envía ------------------------------------------------------------------------------


def test_envia_una_sola_peticion_sin_guardar_la_conversacion():
    proveedor, peticiones = proveedor_con(
        lambda _: httpx2.Response(200, json=cuerpo_openai("Piensa en grupos iguales."))
    )
    respuesta = proveedor.completar(_solicitud())

    assert respuesta.texto == "Piensa en grupos iguales." and respuesta.datos is None
    assert (respuesta.tokens_entrada, respuesta.tokens_salida) == (100, 400)
    [peticion] = peticiones
    assert json.loads(peticion.content) == {
        "model": "modelo-x",
        "instructions": "Eres un tutor.",
        "input": "Explica.",
        "max_output_tokens": 120,
        "store": False,  # OpenAI no guarda la conversación (RNF-S3)
        "temperature": 0.4,
    }


def test_con_razonamiento_no_envia_temperatura():
    proveedor, peticiones = proveedor_con(
        lambda _: httpx2.Response(200, json=cuerpo_openai("Listo."))
    )
    proveedor.completar(_solicitud(razonamiento="low"))
    enviado = json.loads(peticiones[0].content)
    assert enviado["reasoning"] == {"effort": "low"} and "temperature" not in enviado


def test_pide_la_salida_con_el_esquema_estricto():
    proveedor, peticiones = proveedor_con(
        lambda _: httpx2.Response(200, json=cuerpo_openai('{"pasos": ["Uno.", "Dos."]}'))
    )
    respuesta = proveedor.completar(_solicitud(PasosNarrados))

    assert respuesta.datos == PasosNarrados(pasos=["Uno.", "Dos."])
    formato = json.loads(peticiones[0].content)["text"]["format"]
    assert formato["type"] == "json_schema" and formato["strict"] is True
    assert formato["name"] == "PasosNarrados"
    assert formato["schema"]["required"] == ["pasos"]
    assert formato["schema"]["additionalProperties"] is False


# Errores --------------------------------------------------------------------------------------


def test_un_timeout_se_distingue_de_los_demas_errores():
    def agota(peticion):
        raise httpx2.ReadTimeout("tardó demasiado", request=peticion)

    proveedor, peticiones = proveedor_con(agota)
    with pytest.raises(ErrorTimeout):
        proveedor.completar(_solicitud())
    assert len(peticiones) == 1  # los reintentos los decide el adaptador


def test_sin_conexion_es_transitorio_pero_no_timeout():
    def sin_red(peticion):
        raise httpx2.ConnectError("sin red", request=peticion)

    proveedor, _ = proveedor_con(sin_red)
    with pytest.raises(ErrorTransitorio) as error:
        proveedor.completar(_solicitud())
    assert not isinstance(error.value, ErrorTimeout)


@pytest.mark.parametrize(
    ("codigo", "esperado"),
    [
        (429, ErrorTransitorio),
        (500, ErrorTransitorio),
        (503, ErrorTransitorio),
        (400, ErrorPermanente),
        (401, ErrorPermanente),
    ],
)
def test_errores_http(codigo, esperado):
    with pytest.raises(esperado):
        _completar(httpx2.Response(codigo, json={"error": {"message": "x"}}))


@pytest.mark.parametrize("esquema", [None, PasosNarrados])
@pytest.mark.parametrize(
    "respuesta",
    [
        httpx2.Response(200, text="<html>Portal</html>", headers={"content-type": "text/html"}),
        httpx2.Response(200, text="{roto", headers={"content-type": "application/json"}),
        httpx2.Response(200, json={}),
    ],
    ids=["html", "json roto", "json vacío"],
)
def test_una_respuesta_que_no_es_de_openai_es_un_error_permanente(respuesta, esquema):
    with pytest.raises(ErrorPermanente):
        _completar(respuesta, esquema)


# Salidas inservibles: se descartan, pero su costo se conserva -----------------------------------


@pytest.mark.parametrize(
    ("texto", "estado", "esquema"),
    [
        ('{"pasos": ["Primero divid', "incomplete", PasosNarrados),
        ('{"pasos": ["Uno."]}', "incomplete", PasosNarrados),
        ('{"pasos": "no es una lista"}', "completed", PasosNarrados),
        ('{"enunciado": "Falta todo lo demás"}', "completed", EjercicioLLM),
        ("", "completed", PasosNarrados),
        ("Revisa cuántas veces cabe el", "incomplete", None),
        ("", "failed", None),
    ],
)
def test_una_salida_inservible_conserva_sus_tokens(texto, estado, esquema):
    with pytest.raises(ErrorPermanente) as error:
        _completar(httpx2.Response(200, json=cuerpo_openai(texto, estado)), esquema)
    assert (error.value.tokens_entrada, error.value.tokens_salida) == (100, 400)


def test_el_error_no_repite_la_salida_del_modelo():
    """El mensaje va al registro del servidor: no debe llevar contenido."""
    with pytest.raises(ErrorPermanente) as error:
        _completar(
            httpx2.Response(200, json=cuerpo_openai('{"pasos": "contenido reservado"}')),
            PasosNarrados,
        )
    assert "contenido reservado" not in str(error.value)
