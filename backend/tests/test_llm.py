"""Adaptador LLM y su integración con el flujo del ejercicio (tarea 55).

Todo con ProveedorSimulado: la CI nunca gasta tokens ni necesita clave. Se prueba lo que
estrategia_llm.md promete: alias fuera del prompt, filtros antes de mostrar, reintentos,
circuit breaker, tope mensual y degradación a mensajes locales.
"""

import random
import shutil
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest

from tests.conftest import UNIDAD
from tests.test_api_ejercicios import _ejercicio, _incorrecta, _responder, _servir
from tests.test_proveedor_openai import cuerpo_openai, proveedor_con
from tutor.config import get_settings
from tutor.dominio.columnas import con_bloque, separar_bloque, suma_vertical
from tutor.dominio.verbales import _variables
from tutor.llm.adaptador import (
    VARIABLES_POR_PLANTILLA,
    AdaptadorLLM,
    ContextoEjercicio,
    ContextoError,
    ContextoPista,
    PasosNarrados,
    VeredictoTriaje,
    get_adaptador,
)
from tutor.llm.proveedores import (
    ErrorPermanente,
    ErrorTimeout,
    ErrorTransitorio,
    ProveedorSimulado,
)
from tutor.main import app
from tutor.modelos import EventoFiltro, Intento, LlamadaLLM, Unidad


class Reloj:
    def __init__(self):
        self.ahora = 0.0

    def __call__(self) -> float:
        return self.ahora


def _adaptador(proveedor, reloj=None, esperas=None, **ajustes) -> AdaptadorLLM:
    return AdaptadorLLM(
        proveedor,
        get_settings().model_copy(update=ajustes),
        reloj=reloj or Reloj(),
        esperar=(esperas.append if esperas is not None else lambda _: None),
    )


@pytest.fixture
def con_llm(cliente):
    """Conecta un ProveedorSimulado a la API; devuelve una función que lo instala."""

    def instalar(*respuestas, funcion=None, **ajustes) -> ProveedorSimulado:
        proveedor = ProveedorSimulado(list(respuestas), funcion)
        adaptador = _adaptador(proveedor, **ajustes)
        app.dependency_overrides[get_adaptador] = lambda: adaptador
        return proveedor

    return instalar


def _llamadas(sesion) -> list[LlamadaLLM]:
    sesion.expire_all()
    return sesion.query(LlamadaLLM).order_by(LlamadaLLM.id).all()


CTX = ContextoError(
    curso=5,
    enunciado="Reparte 37 láminas en grupos de 6.",
    solucion=["37 : 6 = 6, resto 1"],
    banda="Practicando",
    respuesta_estudiante="7",
    fallos=1,
)


# Sin clave ----------------------------------------------------------------------------------


def test_sin_clave_el_tutor_responde_local_y_no_registra_llamadas(cliente, cabecera, sesion):
    servido = _servir(cliente, cabecera)
    incorrecta = _incorrecta(sesion, servido["servidoId"])
    respuesta = _responder(cliente, cabecera, servido["servidoId"], incorrecta).json()

    assert respuesta["degradado"] is True
    assert respuesta["mensaje"].startswith("Todavía no es.")
    assert _llamadas(sesion) == []


# Integración con el flujo ---------------------------------------------------------------


def test_retroalimentacion_del_llm_personalizada_sin_enviar_el_alias(
    cliente, cabecera, sesion, con_llm
):
    proveedor = con_llm("¡Casi, {nombre}! Revisa cuántas veces cabe el divisor.")
    servido = _servir(cliente, cabecera)
    incorrecta = _incorrecta(sesion, servido["servidoId"])

    respuesta = _responder(cliente, cabecera, servido["servidoId"], incorrecta).json()

    assert respuesta["mensaje"] == "¡Casi, Vale! Revisa cuántas veces cabe el divisor."
    assert respuesta["degradado"] is False
    enviado = proveedor.solicitudes[0]
    assert "Vale" not in enviado.instrucciones + enviado.entrada  # RNF-S3
    assert incorrecta in enviado.entrada
    [llamada] = _llamadas(sesion)
    assert llamada.operacion == "generarRetroalimentacion" and llamada.resultado == "ok"
    assert llamada.version_prompt == "retro-v4" and llamada.costo_usd > 0
    assert llamada.sesion_id is not None


def test_la_respuesta_correcta_no_llama_al_llm(cliente, cabecera, sesion, con_llm):
    proveedor = con_llm()
    servido = _servir(cliente, cabecera)
    correcta = _ejercicio(sesion, servido["servidoId"]).respuesta_final

    respuesta = _responder(cliente, cabecera, servido["servidoId"], correcta).json()

    assert respuesta["resultado"] == "correcta" and respuesta["degradado"] is False
    assert proveedor.solicitudes == []


def test_si_el_llm_revela_la_respuesta_se_filtra_y_se_usa_el_mensaje_local(
    cliente, cabecera, sesion, con_llm
):
    servido = _servir(cliente, cabecera)
    ejercicio = _ejercicio(sesion, servido["servidoId"])
    con_llm(f"Te faltó poco: el resultado es {ejercicio.respuesta_final}.")

    incorrecta = _incorrecta(sesion, servido["servidoId"])
    respuesta = _responder(cliente, cabecera, servido["servidoId"], incorrecta).json()

    assert respuesta["mensaje"].startswith("Todavía no es.")
    assert respuesta["degradado"] is False  # el LLM funciona: solo se descartó este texto
    [llamada] = _llamadas(sesion)
    assert llamada.resultado == "filtrado"
    evento = sesion.query(EventoFiltro).one()
    assert evento.operacion == "generarRetroalimentacion"
    assert ejercicio.respuesta_final in evento.texto_bloqueado


def test_el_mensaje_de_error_no_calcula_la_respuesta_sin_la_coma(
    cliente, cabecera, sesion, con_llm
):
    servido_id = _servir(cliente, cabecera)["servidoId"]
    _ejercicio(sesion, servido_id).respuesta_final = "48,98"
    sesion.commit()
    con_llm("¿Al multiplicar 2449 × 2, te da 4898?")
    respuesta = _responder(cliente, cabecera, servido_id, "3,7").json()
    assert "4898" not in respuesta["mensaje"]


def test_pista_reformulada_y_pista_con_numeros_nuevos(cliente, cabecera, sesion, con_llm):
    con_llm("{nombre}, piensa en armar grupos iguales.", "Prueba con 98765 grupos.")
    servido = _servir(cliente, cabecera)
    ruta = f"/estudiante/servidos/{servido['servidoId']}/pistas"
    ejercicio = _ejercicio(sesion, servido["servidoId"])

    primera = cliente.post(ruta, headers=cabecera).json()
    segunda = cliente.post(ruta, headers=cabecera).json()

    # La pista del banco trae la división escrita: el LLM reformula la frase y el bloque va igual.
    bloque = separar_bloque(ejercicio.pistas[0])[1]
    assert primera["mensaje"] == f"Pista 1: Vale, piensa en armar grupos iguales.\n{bloque}"
    # La segunda inventó un número: se entrega la pista verificada del banco.
    assert segunda["mensaje"] == f"Pista 2: {ejercicio.pistas[1]}"
    assert [ll.resultado for ll in _llamadas(sesion)] == ["ok", "filtrado"]
    assert sesion.query(EventoFiltro).one().operacion == "generarPista"


def test_pista_en_columnas_el_llm_solo_reformula_la_frase(cliente, cabecera, sesion, con_llm):
    # Un salto de línea del LLM no puede pasar por el inicio de la operación.
    proveedor = con_llm("{nombre}, ordena los números\nen columnas.")
    servido = _servir(cliente, cabecera)
    ejercicio = _ejercicio(sesion, servido["servidoId"])
    bloque = suma_vertical([125, 125], 0)
    ejercicio.pistas = [con_bloque("Escribe un número debajo del otro.", bloque)] + list(
        ejercicio.pistas[1:]
    )
    sesion.commit()

    ruta = f"/estudiante/servidos/{servido['servidoId']}/pistas"
    mensaje = cliente.post(ruta, headers=cabecera).json()["mensaje"]

    # El bloque no viaja al LLM (podría desalinearlo) y se agrega tal cual a su frase.
    assert mensaje == f"Pista 1: Vale, ordena los números en columnas.\n{bloque}"
    assert "Escribe un número debajo del otro." in proveedor.solicitudes[0].entrada
    assert "1 2 5" not in proveedor.solicitudes[0].entrada


def test_una_pista_que_dice_la_respuesta_se_bloquea_aunque_el_numero_este_en_el_enunciado(
    cliente, cabecera, sesion, con_llm
):
    servido = _servir(cliente, cabecera)
    ejercicio = _ejercicio(sesion, servido["servidoId"])
    ejercicio.enunciado = "Tenía 12 lápices y regaló 6. ¿Cuántos le quedan?"
    ejercicio.respuesta_final = "6"
    ejercicio.pistas = ["Piensa en una resta.", "Al total réstale lo que regaló.", "Cuenta."]
    sesion.commit()
    con_llm("Le quedan 6.")  # no es un número nuevo: solo lo detiene el filtro de respuesta

    ruta = f"/estudiante/servidos/{servido['servidoId']}/pistas"
    mensaje = cliente.post(ruta, headers=cabecera).json()["mensaje"]

    assert mensaje == "Pista 1: Piensa en una resta."
    assert sesion.query(EventoFiltro).one().texto_bloqueado == "Le quedan 6."


@pytest.mark.parametrize("accion", ["respuestas", "pistas", "no-entiendo"])
def test_un_texto_fuera_de_tono_nunca_llega_al_nino(cliente, cabecera, sesion, con_llm, accion):
    con_llm("Eso está malo, deberías saber dividir.")
    servido_id = _servir(cliente, cabecera)["servidoId"]
    if accion == "respuestas":
        incorrecta = _incorrecta(sesion, servido_id)
        respuesta = _responder(cliente, cabecera, servido_id, incorrecta)
    else:
        respuesta = cliente.post(f"/estudiante/servidos/{servido_id}/{accion}", headers=cabecera)
    assert respuesta.status_code == 200 and "malo" not in respuesta.json()["mensaje"]
    assert "malo" in sesion.query(EventoFiltro).one().texto_bloqueado


@pytest.mark.parametrize("agregado", ["Da 98765.", "Esto está malo."])
def test_una_narracion_con_un_numero_inventado_o_mal_tono_usa_los_pasos_del_banco(
    cliente, cabecera, sesion, con_llm, agregado
):
    servido_id = _servir(cliente, cabecera)["servidoId"]
    original = _ejercicio(sesion, servido_id)
    incorrecta = _incorrecta(sesion, servido_id)
    for _ in range(3):
        _responder(cliente, cabecera, servido_id, incorrecta)
    pasos = list(original.solucion_referencia)
    con_llm(PasosNarrados(pasos=[*pasos[:-1], f"{pasos[-1]} {agregado}"]))

    guiada = cliente.post(f"/estudiante/servidos/{servido_id}/resolver-juntos", headers=cabecera)

    assert guiada.json()["pasos"] == pasos
    assert sesion.query(EventoFiltro).one().operacion == "narrarExplicacionGuiada"


def test_no_entiendo_pide_una_explicacion_mas_simple(cliente, cabecera, sesion, con_llm):
    proveedor = con_llm("Imagina que repartes dulces entre amigos, {nombre}.")
    servido = _servir(cliente, cabecera)

    bloque = separar_bloque(_ejercicio(sesion, servido["servidoId"]).pistas[0])[1]
    ruta = f"/estudiante/servidos/{servido['servidoId']}/no-entiendo"
    mensaje = cliente.post(ruta, headers=cabecera).json()["mensaje"]

    assert mensaje == f"Imagina que repartes dulces entre amigos, Vale.\n{bloque}"
    assert "palabras más simples" in proveedor.solicitudes[0].entrada


def test_resolver_juntos_con_pasos_narrados(cliente, cabecera, sesion, con_llm):
    servido = _servir(cliente, cabecera)
    servido_id = servido["servidoId"]
    original = _ejercicio(sesion, servido_id)
    incorrecta = _incorrecta(sesion, servido_id)
    for _ in range(3):
        _responder(cliente, cabecera, servido_id, incorrecta)
    narrados = [f"Miremos este paso juntos, {{nombre}}. {p}" for p in original.solucion_referencia]
    con_llm(PasosNarrados(pasos=narrados))

    guiada = cliente.post(f"/estudiante/servidos/{servido_id}/resolver-juntos", headers=cabecera)

    assert guiada.json()["pasos"] == [p.replace("{nombre}", "Vale") for p in narrados]


def test_resolver_juntos_descarta_una_narracion_con_otra_cantidad_de_pasos(
    cliente, cabecera, sesion, con_llm
):
    servido = _servir(cliente, cabecera)
    servido_id = servido["servidoId"]
    original = _ejercicio(sesion, servido_id)
    incorrecta = _incorrecta(sesion, servido_id)
    for _ in range(3):
        _responder(cliente, cabecera, servido_id, incorrecta)
    con_llm(PasosNarrados(pasos=["Un solo paso."]))

    guiada = cliente.post(f"/estudiante/servidos/{servido_id}/resolver-juntos", headers=cabecera)

    assert guiada.json()["pasos"] == original.solucion_referencia
    assert _llamadas(sesion)[-1].resultado == "filtrado"


@pytest.mark.parametrize("texto", ['{"pasos": ["Primero divid', "{}"])
def test_resolver_juntos_con_una_salida_rota_usa_los_pasos_del_banco(
    cliente, cabecera, sesion, texto
):
    """Con el cliente real de OpenAI: el JSON roto llegaba hasta el niño como error 500."""
    servido_id = _servir(cliente, cabecera)["servidoId"]
    original = _ejercicio(sesion, servido_id)
    for _ in range(3):
        _responder(cliente, cabecera, servido_id, _incorrecta(sesion, servido_id))
    estado = "completed" if texto == "{}" else "incomplete"
    proveedor, _ = proveedor_con(lambda _: httpx2.Response(200, json=cuerpo_openai(texto, estado)))
    app.dependency_overrides[get_adaptador] = lambda: _adaptador(proveedor)

    guiada = cliente.post(f"/estudiante/servidos/{servido_id}/resolver-juntos", headers=cabecera)

    assert guiada.status_code == 200
    assert guiada.json()["pasos"] == original.solucion_referencia
    [llamada] = _llamadas(sesion)
    assert llamada.resultado == "error" and llamada.costo_usd > 0


# Resiliencia y costo (estrategia_llm.md §5) ---------------------------------------------


def test_reintenta_los_errores_transitorios_con_espera(sesion):
    esperas = []
    proveedor = ProveedorSimulado([ErrorTimeout("lento"), ErrorTransitorio("503"), "Bien."])
    adaptador = _adaptador(proveedor, esperas=esperas, llm_reintentos=2)

    assert adaptador.retroalimentacion(sesion, CTX) == "Bien."
    assert esperas == [0.5, 2.0]
    # Una fila por intento: cada uno pudo costar.
    assert [ll.resultado for ll in _llamadas(sesion)] == ["timeout", "error", "ok"]


def test_una_salida_inservible_tambien_cuenta_para_el_gasto(sesion):
    error = ErrorPermanente("La salida no cumple.", tokens_entrada=100, tokens_salida=400)
    adaptador = _adaptador(ProveedorSimulado([error]))

    assert adaptador.retroalimentacion(sesion, CTX) is None
    [llamada] = _llamadas(sesion)
    assert llamada.resultado == "error"
    assert (llamada.tokens_entrada, llamada.tokens_salida) == (100, 400)
    assert llamada.costo_usd == Decimal("0.000520")  # 100 · 0,20 + 400 · 1,25 por millón
    assert adaptador.gasto_del_mes(sesion) == llamada.costo_usd


def test_los_reintentos_de_una_operacion_cuentan_como_una_falla_para_el_corte(sesion):
    proveedor = ProveedorSimulado([ErrorTimeout("lento")] * 3 + ["Bien."])
    adaptador = _adaptador(proveedor, llm_reintentos=2, llm_fallos_para_corte=2)

    assert adaptador.retroalimentacion(sesion, CTX) is None
    assert adaptador.retroalimentacion(sesion, CTX) == "Bien."


def test_agotados_los_reintentos_devuelve_none_y_registra_el_timeout(sesion):
    proveedor = ProveedorSimulado([ErrorTimeout("lento")] * 3)
    adaptador = _adaptador(proveedor, llm_reintentos=2)

    assert adaptador.retroalimentacion(sesion, CTX) is None
    assert len(proveedor.solicitudes) == 3
    assert [ll.resultado for ll in _llamadas(sesion)] == ["timeout"] * 3


class ProveedorLento:
    """Agota siempre el tiempo que le dan, avanzando el reloj de la prueba."""

    nombre = "lento"

    def __init__(self, reloj: Reloj):
        self.reloj, self.tiempos = reloj, []

    def completar(self, solicitud):
        self.tiempos.append(solicitud.timeout)
        self.reloj.ahora += solicitud.timeout
        raise ErrorTimeout("lento")


def _con_proveedor_lento() -> tuple[AdaptadorLLM, Reloj]:
    reloj = Reloj()

    def esperar(segundos: float) -> None:
        reloj.ahora += segundos

    proveedor = ProveedorLento(reloj)
    return AdaptadorLLM(proveedor, get_settings(), reloj=reloj, esperar=esperar), reloj


def test_el_nino_nunca_espera_mas_que_el_presupuesto_total(sesion):
    """Con tres intentos de 8 s y sus esperas, la app se rendía mucho antes que el servidor."""
    adaptador, reloj = _con_proveedor_lento()

    assert adaptador.retroalimentacion(sesion, CTX) is None

    assert reloj.ahora <= get_settings().llm_presupuesto_segundos == 7.0
    assert adaptador.proveedor.tiempos == [5.0, 1.5]  # el segundo usa solo lo que queda


def test_la_generacion_fuera_de_linea_no_usa_el_presupuesto(sesion):
    adaptador, reloj = _con_proveedor_lento()
    assert adaptador.triaje(sesion, 4, "{}") is None
    assert adaptador.proveedor.tiempos == [get_settings().llm_timeout_fuera_de_linea] * 3


def test_un_error_permanente_no_se_reintenta(sesion):
    proveedor = ProveedorSimulado([ErrorPermanente("clave inválida"), "no se usa"])
    adaptador = _adaptador(proveedor)

    assert adaptador.retroalimentacion(sesion, CTX) is None
    assert len(proveedor.solicitudes) == 1


def test_circuit_breaker_corta_y_luego_reintenta(sesion):
    reloj = Reloj()
    proveedor = ProveedorSimulado([ErrorPermanente("x"), ErrorPermanente("x"), "Volví."])
    adaptador = _adaptador(proveedor, reloj, llm_fallos_para_corte=2, llm_segundos_de_corte=60)

    adaptador.retroalimentacion(sesion, CTX)
    adaptador.retroalimentacion(sesion, CTX)
    assert adaptador.retroalimentacion(sesion, CTX) is None  # abierto: ni siquiera llama
    assert len(proveedor.solicitudes) == 2

    reloj.ahora = 61
    assert adaptador.retroalimentacion(sesion, CTX) == "Volví."
    assert [ll.resultado for ll in _llamadas(sesion)] == ["error", "error", "degradado", "ok"]


def test_al_llegar_al_tope_mensual_no_llama(sesion):
    sesion.add(
        LlamadaLLM(
            operacion="generarPista",
            modelo="m",
            version_prompt="v",
            resultado="ok",
            costo_usd=Decimal("5"),
        )
    )
    sesion.flush()
    proveedor = ProveedorSimulado(["no se usa"])
    adaptador = _adaptador(proveedor, llm_tope_usd=Decimal("5"))

    assert adaptador.retroalimentacion(sesion, CTX) is None
    assert proveedor.solicitudes == []
    assert _llamadas(sesion)[-1].resultado == "tope"


def _gasto(sesion, usd: str, operacion="generarPista", **campos) -> None:
    sesion.add(
        LlamadaLLM(
            operacion=operacion,
            modelo="m",
            version_prompt="v",
            resultado="ok",
            costo_usd=Decimal(usd),
            **campos,
        )
    )
    sesion.flush()


def test_el_tope_cuenta_solo_el_mes_en_curso(sesion):
    inicio = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    _gasto(sesion, "50", creado_en=inicio - timedelta(seconds=1))
    _gasto(sesion, "0.25", creado_en=inicio)
    adaptador = _adaptador(ProveedorSimulado(["Bien."]))
    assert adaptador.gasto_del_mes(sesion) == Decimal("0.25")
    assert adaptador.retroalimentacion(sesion, CTX) == "Bien."


@pytest.mark.parametrize(("gasto", "avisa"), [("3.99", False), ("4.00", True)])
def test_avisa_al_llegar_al_80_por_ciento_del_tope(sesion, caplog, gasto, avisa):
    _gasto(sesion, gasto)
    assert _adaptador(ProveedorSimulado(["Bien."])).retroalimentacion(sesion, CTX) == "Bien."
    assert ("del tope mensual" in caplog.text) is avisa


def test_la_generacion_tiene_su_propio_tope_y_no_deja_a_los_ninos_sin_llm(sesion):
    for operacion in ("generarEjercicio", "triajeEjercicio", "resolverEjercicio"):
        _gasto(sesion, "0.67", operacion)  # US$2,01 entre las tres
    proveedor = ProveedorSimulado(["Bien."])
    adaptador = _adaptador(proveedor)

    assert adaptador.resolver(sesion, 4, "E", "numerico") is None
    assert adaptador.triaje(sesion, 4, "{}") is None
    assert proveedor.solicitudes == []
    assert adaptador.retroalimentacion(sesion, CTX) == "Bien."
    assert [ll.resultado for ll in _llamadas(sesion)][-3:] == ["tope", "tope", "ok"]


def test_lo_gastado_con_los_ninos_no_frena_la_generacion(sesion):
    _gasto(sesion, "3")
    proveedor = ProveedorSimulado([VeredictoTriaje(veredicto="ok", razones=[])])
    assert _adaptador(proveedor).triaje(sesion, 4, "{}") is not None


def test_un_exito_reinicia_la_cuenta_del_circuito(sesion):
    falla = ErrorPermanente("x")
    proveedor = ProveedorSimulado([falla, "Bien.", falla, "Bien."])
    adaptador = _adaptador(proveedor, llm_fallos_para_corte=2)
    textos = [adaptador.retroalimentacion(sesion, CTX) for _ in range(4)]
    assert textos == [None, "Bien.", None, "Bien."]


def test_lo_filtrado_tambien_cuesta(sesion):
    adaptador = _adaptador(ProveedorSimulado(["La respuesta es 6."]))
    assert adaptador.retroalimentacion(sesion, CTX, aceptable=lambda _: False) is None
    [llamada] = _llamadas(sesion)
    assert llamada.resultado == "filtrado" and llamada.costo_usd > 0


def test_costo_segun_precios_configurados(sesion):
    adaptador = _adaptador(
        ProveedorSimulado(),
        llm_precio_entrada_usd_mtok=Decimal("0.20"),
        llm_precio_salida_usd_mtok=Decimal("1.25"),
    )
    assert adaptador._costo(1_000_000, 1_000_000) == Decimal("1.45")


def test_sin_temperatura_si_el_modelo_no_la_acepta(sesion):
    proveedor = ProveedorSimulado(["Bien."])
    _adaptador(proveedor, llm_usar_temperatura=False).retroalimentacion(sesion, CTX)
    assert proveedor.solicitudes[0].temperatura is None


def test_el_chat_con_el_nino_no_razona_y_usa_el_timeout_corto(sesion):
    proveedor = ProveedorSimulado(["Bien."])
    _adaptador(proveedor).retroalimentacion(sesion, CTX)
    enviada = proveedor.solicitudes[0]
    assert enviada.razonamiento is None
    assert enviada.timeout == get_settings().llm_timeout_segundos


def test_el_pipeline_de_generacion_razona_con_mas_tiempo(sesion):
    from tutor.llm.adaptador import SolucionLLM, VeredictoTriaje

    proveedor = ProveedorSimulado(
        [
            SolucionLLM(pasos=["4 + 5 = 9"], respuesta_final="9"),
            VeredictoTriaje(veredicto="ok", razones=[]),
        ]
    )
    adaptador = _adaptador(proveedor, llm_razonamiento_fuera_de_linea="low")
    adaptador.resolver(sesion, 4, "¿Cuánto es 4 + 5?", "numerico")
    adaptador.triaje(sesion, 4, "{}")
    assert len(proveedor.solicitudes) == 2
    for enviada in proveedor.solicitudes:
        assert enviada.razonamiento == "low"
        assert enviada.timeout == get_settings().llm_timeout_fuera_de_linea


def test_razonamiento_vacio_desactiva_el_razonamiento(sesion):
    from tutor.llm.adaptador import VeredictoTriaje

    proveedor = ProveedorSimulado([VeredictoTriaje(veredicto="ok", razones=[])])
    _adaptador(proveedor, llm_razonamiento_fuera_de_linea="").triaje(sesion, 4, "{}")
    assert proveedor.solicitudes[0].razonamiento is None


# Prompts --------------------------------------------------------------------------------------

REALES = Path(get_settings().prompts_dir)


@pytest.fixture
def prompts_editables(tmp_path) -> Path:
    """Copia de los prompts que la prueba puede estropear."""
    return shutil.copytree(REALES, tmp_path / "prompts")


DEFECTOS = {
    "variable inexistente": "{#- version: retro-x -#}{{ no_existe }}",
    "sintaxis": "{#- version: retro-x -#}{% if banda %}",
    "filtro inexistente": "{#- version: retro-x -#}{{ banda | no_existe }}",
    "operación imposible": "{#- version: retro-x -#}{{ banda + 1 }}",
    "sin versión": "Hola.",
}


@pytest.mark.parametrize("defecto", DEFECTOS)
def test_un_prompt_defectuoso_no_pierde_el_intento(
    cliente, cabecera, sesion, con_llm, prompts_editables, defecto
):
    (prompts_editables / "retroalimentacion.jinja").write_text(DEFECTOS[defecto], "utf-8")
    proveedor = con_llm("no se usa", prompts_dir=str(prompts_editables))
    servido_id = _servir(cliente, cabecera)["servidoId"]

    respuesta = _responder(cliente, cabecera, servido_id, _incorrecta(sesion, servido_id))

    assert respuesta.status_code == 200
    assert respuesta.json()["degradado"] is True
    assert respuesta.json()["mensaje"].startswith("Todavía no es.")
    assert sesion.query(Intento).count() == 1
    assert proveedor.solicitudes == []
    [llamada] = _llamadas(sesion)
    assert (llamada.resultado, llamada.version_prompt) == ("error", "desconocida")


def test_un_prompt_de_sistema_defectuoso_tambien_degrada(sesion, prompts_editables):
    (prompts_editables / "tutor-sistema.jinja").unlink()
    adaptador = _adaptador(ProveedorSimulado(["no"]), prompts_dir=str(prompts_editables))
    assert adaptador.retroalimentacion(sesion, CTX) is None


def test_validar_prompts_acepta_los_reales():
    assert _adaptador(None).validar_prompts() == []


@pytest.mark.parametrize("defecto", sorted(set(DEFECTOS) - {"operación imposible"}))
def test_validar_prompts_nombra_el_que_falla(prompts_editables, defecto):
    (prompts_editables / "retroalimentacion.jinja").write_text(DEFECTOS[defecto], "utf-8")
    [error] = _adaptador(None, prompts_dir=str(prompts_editables)).validar_prompts()
    assert error.startswith("retroalimentacion: ")


def test_validar_prompts_revisa_tambien_las_ramas_que_casi_no_se_usan(prompts_editables):
    """Renderizar con datos de ejemplo no basta: el error puede estar dentro de un if."""
    archivo = prompts_editables / "pista.jinja"
    texto = archivo.read_text("utf-8")
    archivo.write_text(texto + "{% if simplificar %}{{ nombre }}{% endif %}", "utf-8")
    assert _adaptador(None, prompts_dir=str(prompts_editables)).validar_prompts() == [
        "pista: usa variables que no recibe (nombre)"
    ]


def test_validar_prompts_conoce_todas_las_plantillas(prompts_editables):
    for archivo in prompts_editables.glob("*.jinja"):
        archivo.unlink()
    errores = _adaptador(None, prompts_dir=str(prompts_editables)).validar_prompts()
    assert {e.split(":")[0] for e in errores} == {p.stem for p in REALES.glob("*.jinja")}


def test_validar_prompts_usa_las_variables_que_el_codigo_entrega(sesion, estudiante):
    """Si alguien agrega o quita una variable en el código, la lista se actualiza con ella."""
    adaptador = _adaptador(ProveedorSimulado(["Bien."] * 6))
    entregadas, render = {}, adaptador.prompts.render

    def anotar(nombre, **variables):
        entregadas[nombre] = set(variables)
        return render(nombre, **variables)

    adaptador.prompts.render = anotar
    pista = ContextoPista(5, "E", ["a"], "Empezando", pista="p")
    adaptador.retroalimentacion(sesion, CTX)
    adaptador.pista(sesion, pista)
    adaptador._preparar("explicacion-guiada", vars(ContextoEjercicio(5, "E", ["a"], "b")), None)
    adaptador.resolver(sesion, 5, "E", "numerico")
    adaptador.triaje(sesion, 5, "{}")
    unidad = sesion.get(Unidad, UNIDAD)
    adaptador.generar_ejercicio(sesion, _variables(sesion, unidad, 1, "numerico", random.Random(1)))
    assert entregadas == VARIABLES_POR_PLANTILLA


def test_el_prompt_recibe_la_racha_previa_al_error(cliente, cabecera, sesion, con_llm):
    proveedor = con_llm("Revisa el primer paso, {nombre}.")
    for _ in range(2):
        servido_id = _servir(cliente, cabecera)["servidoId"]
        _responder(cliente, cabecera, servido_id, _ejercicio(sesion, servido_id).respuesta_final)
    servido_id = _servir(cliente, cabecera)["servidoId"]
    _responder(cliente, cabecera, servido_id, _incorrecta(sesion, servido_id))
    assert "2 correctas seguidas antes de este error" in proveedor.solicitudes[0].entrada


def test_el_prompt_lleva_el_consejo_revisado_del_error(cliente, cabecera, sesion, con_llm):
    """Solo con la causa ("restó la fracción menor de la mayor"), el modelo la leyó como una
    instrucción y aconsejó justo el error (12-dic-2026)."""
    proveedor = con_llm(*["Revisa el último paso, {nombre}."] * 2)
    servido_id = _servir(cliente, cabecera)["servidoId"]
    error = _ejercicio(sesion, servido_id).errores_comunes[0]
    _responder(cliente, cabecera, servido_id, error["respuesta"])
    _responder(cliente, cabecera, servido_id, _incorrecta(sesion, servido_id))

    conocido, desconocido = (s.entrada for s in proveedor.solicitudes)
    assert f"es el error, no una instrucción): {error['causa']}." in conocido
    assert f'CONSEJO CORRECTO, ya revisado: "{error["retroalimentacion"]}"' in conocido
    assert "CONSEJO" not in desconocido and "no inventes una causa" in desconocido


def test_la_explicacion_guiada_autoriza_mostrar_la_respuesta(sesion):
    """El sistema prohíbe dar la respuesta y esta operación la necesita: sin la excepción a la
    vista del modelo, las dos instrucciones se contradicen."""
    proveedor = ProveedorSimulado([PasosNarrados(pasos=["Uno."])])
    _adaptador(proveedor).explicacion_guiada(sesion, CTX)
    [enviada] = proveedor.solicitudes
    assert "salvo que la instrucción del mensaje lo permita" in enviada.instrucciones
    assert "Excepción a la regla 1" in enviada.entrada


@pytest.mark.parametrize("plantilla", ["retroalimentacion", "pista"])
def test_los_demas_mensajes_no_autorizan_mostrar_la_respuesta(plantilla):
    assert "Excepción" not in (REALES / f"{plantilla}.jinja").read_text("utf-8")


def test_todas_las_plantillas_se_renderizan():
    """StrictUndefined: si una plantilla pide una variable que el código no entrega, falla aquí
    y no en producción."""
    from dataclasses import asdict

    prompts = _adaptador(None).prompts
    base = asdict(ContextoEjercicio(5, "E", ["a", "b"], "Empezando"))
    prompts.render("retroalimentacion", **asdict(CTX))
    for simplificar in (False, True):
        prompts.render("pista", **asdict(ContextoPista(**base, pista="p", simplificar=simplificar)))
    prompts.render("explicacion-guiada", **base)
    prompts.render("tutor-sistema")


# Aviso de modo local (RNF-R3) ----------------------------------------------------------------


def _ruta(servido_id: str, accion: str) -> str:
    return f"/estudiante/servidos/{servido_id}/{accion}"


def _correcta(cliente, cabecera, sesion) -> dict:
    servido_id = _servir(cliente, cabecera)["servidoId"]
    bien = _ejercicio(sesion, servido_id).respuesta_final
    return _responder(cliente, cabecera, servido_id, bien).json()


def test_una_respuesta_correcta_informa_si_el_llm_esta_disponible(
    cliente, cabecera, sesion, con_llm
):
    """La ruta correcta no llama al LLM, así que hay que preguntarle al adaptador."""
    assert _correcta(cliente, cabecera, sesion)["degradado"] is True  # sin clave

    proveedor = con_llm(funcion=_falla, llm_reintentos=0, llm_fallos_para_corte=1)
    assert _correcta(cliente, cabecera, sesion)["degradado"] is False
    servido_id = _servir(cliente, cabecera)["servidoId"]
    _responder(cliente, cabecera, servido_id, _incorrecta(sesion, servido_id))  # abre el circuito
    assert len(proveedor.solicitudes) == 1
    assert _correcta(cliente, cabecera, sesion)["degradado"] is True


def test_sin_presupuesto_una_respuesta_correcta_avisa(cliente, cabecera, sesion, con_llm):
    con_llm(llm_tope_usd=Decimal("0"))
    assert _correcta(cliente, cabecera, sesion)["degradado"] is True


def _falla(_):
    raise ErrorPermanente("caído")


@pytest.mark.parametrize(
    ("llm", "degradado"),
    [
        (None, True),
        (_falla, True),
        (lambda _: "Piensa en repartir en partes iguales.", False),
        # Funciona, pero el filtro rechazó este texto: el tutor no está descansando.
        (lambda _: "Prueba con 98765 grupos.", False),
    ],
)
@pytest.mark.parametrize("accion", ["pistas", "no-entiendo"])
def test_las_ayudas_avisan_si_el_tutor_esta_en_modo_local(
    cliente, cabecera, con_llm, accion, llm, degradado
):
    if llm:
        con_llm(funcion=llm)
    servido_id = _servir(cliente, cabecera)["servidoId"]
    ayuda = cliente.post(_ruta(servido_id, accion), headers=cabecera).json()
    assert ayuda["degradado"] is degradado


@pytest.mark.parametrize("disponible", [True, False])
def test_resolver_juntos_avisa_si_el_tutor_esta_en_modo_local(
    cliente, cabecera, sesion, con_llm, disponible
):
    servido_id = _servir(cliente, cabecera)["servidoId"]
    incorrecta = _incorrecta(sesion, servido_id)
    for _ in range(3):
        _responder(cliente, cabecera, servido_id, incorrecta)
    if disponible:
        con_llm(PasosNarrados(pasos=list(_ejercicio(sesion, servido_id).solucion_referencia)))
    guiada = cliente.post(_ruta(servido_id, "resolver-juntos"), headers=cabecera).json()
    assert guiada["degradado"] is not disponible


def test_un_reintento_repite_tambien_el_aviso(cliente, cabecera, con_llm):
    con_llm("Piensa en repartir en partes iguales.")
    servido_id = _servir(cliente, cabecera)["servidoId"]
    con_clave = {**cabecera, "Idempotency-Key": "clave-1234"}
    primera, segunda = (
        cliente.post(_ruta(servido_id, "pistas"), headers=con_clave).json() for _ in range(2)
    )
    assert primera == segunda and primera["degradado"] is False
