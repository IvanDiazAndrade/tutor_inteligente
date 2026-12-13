"""Reposición de problemas verbales y revisión humana (F5, CU-7, CU-14).

Todo con ProveedorSimulado: la CI nunca gasta tokens. Se prueba que nada generado por el LLM
entra en rotación sin pasar las capas 1-2 y la revisión humana, y que sin LLM no pasa nada.
"""

import argparse
import itertools
import random
from contextlib import nullcontext
from datetime import timedelta

import pytest

from tests.test_llm import _adaptador
from tutor.catalogo import RUTA_POR_DEFECTO, cargar_catalogo, leer_catalogo
from tutor.dominio import planilla, revision
from tutor.dominio.verbales import OBJETIVO, reponer_verbales
from tutor.llm.adaptador import (
    AdaptadorLLM,
    EjercicioLLM,
    ErrorComunLLM,
    SolucionLLM,
    VeredictoTriaje,
)
from tutor.llm.proveedores import ErrorPermanente, ProveedorSimulado
from tutor.modelos import Ejercicio, LlamadaLLM


@pytest.fixture
def catalogo(sesion):
    cargar_catalogo(sesion, leer_catalogo(RUTA_POR_DEFECTO))
    sesion.commit()


def _miles(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def problema_dinero(n: int, paso_mal: bool = False) -> EjercicioLLM:
    """Un problema distinto por cada n: el cuaderno cuesta $1.000 + 10n."""
    cuaderno, lapiz, billete = 1000 + 10 * n, 350, 2000
    gasto = cuaderno + lapiz
    escrito = gasto + (100 if paso_mal else 0)
    vuelto = billete - escrito
    return EjercicioLLM(
        enunciado=(
            f"Sofía compra un cuaderno de ${_miles(cuaderno)} y un lápiz de ${lapiz}. "
            f"Paga con ${_miles(billete)}. ¿Cuánto dinero recibe de vuelto?"
        ),
        formato_respuesta="numerico",
        respuesta_final=f"${vuelto}",
        solucion_referencia=[
            f"Se suma lo que gasta: {_miles(cuaderno)} + {lapiz} = {_miles(escrito)}.",
            f"Se resta del billete: {_miles(billete)} − {_miles(escrito)} = {vuelto}.",
            f"Recibe ${vuelto} de vuelto.",
        ],
        errores_comunes=[
            ErrorComunLLM(
                respuesta=_miles(gasto),
                causa="respondió lo que gastó",
                retroalimentacion="Eso es lo que gastó; la pregunta es el vuelto.",
            )
        ],
        pistas=[
            "Primero averigua cuánto gasta.",
            "Suma el cuaderno y el lápiz.",
            "Ahora resta el gasto del billete.",
        ],
    )


def problema_fracciones(n: int) -> EjercicioLLM:
    a = n % 3 + 1  # 1/8, 2/8 o 3/8 más 4/8
    return EjercicioLLM(
        enunciado=f"Ana comió {a}/8 de una torta y Luis 4/8 (vez {n}). ¿Cuánto comieron juntos?",
        formato_respuesta="fraccion",
        respuesta_final=f"{a + 4}/8",
        solucion_referencia=[f"{a}/8 + 4/8 = {a + 4}/8.", f"Comieron {a + 4}/8."],
        errores_comunes=[
            ErrorComunLLM(
                respuesta=f"{a + 4}/16",
                causa="sumó los denominadores",
                retroalimentacion="Con igual denominador se suman solo los numeradores.",
            )
        ],
        pistas=[
            "Fíjate en los denominadores.",
            "Son iguales: se mantienen.",
            "Ahora suma los numeradores.",
        ],
    )


def simulador(generar=problema_dinero, triaje="ok", segunda=None, fallar_desde=None):
    """Responde según lo que se pide: ejercicio, triaje o segunda resolución."""
    contador = itertools.count(1)

    def responder(solicitud):
        if solicitud.esquema is EjercicioLLM:
            n = next(contador)
            if fallar_desde and n >= fallar_desde:
                raise ErrorPermanente("la API rechazó la solicitud")
            return generar(n)
        if solicitud.esquema is VeredictoTriaje:
            if isinstance(triaje, Exception):
                raise triaje
            return VeredictoTriaje(veredicto=triaje, razones=[])
        assert solicitud.esquema is SolucionLLM
        respuesta = segunda or "5/8"
        return SolucionLLM(pasos=["..."], respuesta_final=respuesta)

    return ProveedorSimulado(funcion=responder)


def _llm(sesion, estado=None) -> list[Ejercicio]:
    sesion.expire_all()
    consulta = sesion.query(Ejercicio).filter(Ejercicio.fuente == "llm")
    if estado:
        consulta = consulta.filter(Ejercicio.estado == estado)
    return consulta.all()


# Reposición (capas 0-3) ---------------------------------------------------------------


def test_sin_clave_el_lote_se_pospone_y_no_se_genera_nada(sesion, catalogo):
    resultado = reponer_verbales(sesion, AdaptadorLLM(None))
    assert resultado.pospuesto and not _llm(sesion)


def test_genera_hasta_completar_cada_celda_y_queda_esperando_revision(sesion, catalogo):
    adaptador = _adaptador(simulador())
    resultado = reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA7"])
    assert resultado.verificados == 3 * OBJETIVO["4B-OA7"] and resultado.descartados == 0
    verificados = _llm(sesion, "verificado")
    assert len(verificados) == 15 and not _llm(sesion, "activo")  # nada en rotación sin revisor
    e = verificados[0]
    assert e.veredicto_triaje == "ok" and e.version_prompt == "gen-v4"
    assert "$" not in e.respuesta_final and "." not in e.respuesta_final  # forma canónica
    llamadas = {ll.operacion for ll in sesion.query(LlamadaLLM)}
    assert llamadas == {"generarEjercicio", "triajeEjercicio"}
    # La celda ya está completa: una segunda pasada no genera ni gasta.
    assert reponer_verbales(sesion, adaptador, unidades=["4B-OA7"]).verificados == 0


def test_un_problema_a_medio_verificar_no_queda_en_el_banco(sesion, catalogo):
    """Cada llamada al LLM hace commit: el borrador no puede guardarse antes de terminar."""
    proveedor, durante_el_triaje = simulador(), []
    responder = proveedor._funcion

    def espiar(solicitud):
        if solicitud.esquema is VeredictoTriaje:
            durante_el_triaje.append(len(_llm(sesion)))
        return responder(solicitud)

    proveedor._funcion = espiar
    reponer_verbales(sesion, _adaptador(proveedor), random.Random(1), ["4B-OA3"])
    assert durante_el_triaje and durante_el_triaje == list(range(len(durante_el_triaje)))


def test_un_paso_mal_calculado_se_descarta_con_su_motivo(sesion, catalogo):
    adaptador = _adaptador(simulador(lambda n: problema_dinero(n, paso_mal=(n == 1))))
    resultado = reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA7"])
    assert resultado.descartados == 1 and resultado.verificados == 15
    [descartado] = _llm(sesion, "descartado")
    assert "paso aritmético incorrecto" in descartado.motivo_descarte


def test_un_enunciado_repetido_se_descarta(sesion, catalogo):
    adaptador = _adaptador(simulador(lambda n: problema_dinero(1)))
    resultado = reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA3"])
    assert resultado.verificados == 1  # el primero; los demás repiten el enunciado
    assert all("repite" in m for m in resultado.motivos) and resultado.descartados >= 2


def test_fracciones_se_resuelven_dos_veces_y_se_descarta_si_no_coinciden(sesion, catalogo):
    adaptador = _adaptador(simulador(problema_fracciones, segunda="1/2"))
    resultado = reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA9"])
    assert resultado.verificados == 0 and resultado.descartados > 0
    assert all("segunda resolución" in m for m in resultado.motivos)
    operaciones = {ll.operacion for ll in sesion.query(LlamadaLLM)}
    assert "resolverEjercicio" in operaciones


def test_fracciones_que_coinciden_quedan_verificadas(sesion, catalogo):
    # problema_fracciones(n): a = n % 3 + 1. Con la segunda resolución calculada igual.
    def coincide(n):
        return problema_fracciones(n)

    proveedor = simulador(coincide)
    respuestas = iter(f"{n % 3 + 1 + 4}/8" for n in itertools.count(1))
    original = proveedor._funcion

    def con_segunda(solicitud):
        if solicitud.esquema is SolucionLLM:
            return SolucionLLM(pasos=["..."], respuesta_final=next(respuestas))
        return original(solicitud)

    proveedor._funcion = con_segunda
    resultado = reponer_verbales(sesion, _adaptador(proveedor), random.Random(1), ["4B-OA9"])
    assert resultado.verificados == 3 and resultado.descartados == 0


def test_sin_triaje_el_ejercicio_igual_queda_para_revision(sesion, catalogo):
    adaptador = _adaptador(simulador(triaje=ErrorPermanente("sin triaje")))
    reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA3"])
    assert {e.veredicto_triaje for e in _llm(sesion, "verificado")} == {None}


def test_si_el_llm_deja_de_responder_el_lote_se_pospone(sesion, catalogo):
    adaptador = _adaptador(simulador(fallar_desde=3))
    resultado = reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA7"])
    assert resultado.pospuesto and resultado.verificados == 2


def test_en_un_oa_de_fracciones_no_sirve_un_problema_de_pesos_enteros(sesion, catalogo):
    resultado = reponer_verbales(sesion, _adaptador(simulador()), random.Random(1), ["5B-OA13"])
    assert resultado.verificados == 0 and resultado.descartados == 18  # 6 por nivel
    assert all("fracciones y decimales" in motivo for motivo in resultado.motivos)


def test_el_prompt_de_un_oa_de_fracciones_lo_pide_explicito(sesion, catalogo):
    proveedor = simulador(problema_fracciones)
    reponer_verbales(sesion, _adaptador(proveedor), random.Random(1), ["5B-OA13"])
    assert "sumar o restar fracciones" in proveedor.solicitudes[0].entrada
    proveedor = simulador()
    reponer_verbales(sesion, _adaptador(proveedor), random.Random(1), ["4B-OA7"])
    assert "fracciones" not in proveedor.solicitudes[0].entrada


# Revisión humana (capa 4) --------------------------------------------------------------


@pytest.fixture
def pendientes(sesion, catalogo):
    adaptador = _adaptador(simulador(triaje="ok"))
    reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA3"])
    adaptador = _adaptador(simulador(lambda n: problema_dinero(n + 50), triaje="dudoso"))
    reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA5"])
    return revision.pendientes(sesion)


def test_los_dudosos_se_revisan_primero(pendientes):
    assert [e.veredicto_triaje for e in pendientes] == ["dudoso"] * 3 + ["ok"] * 3


def test_aprobar_pone_en_rotacion_y_registra_al_revisor(sesion, pendientes):
    e = pendientes[0]
    revision.aprobar(sesion, revision.buscar(sesion, str(e.id)[:8]), "Benjamín")
    assert e.estado == "activo" and e.revisado_por == "Benjamín" and e.revisado_en
    with pytest.raises(ValueError):
        revision.aprobar(sesion, e, "Benjamín")  # ya no está verificado


def test_descartar_un_activo_lo_retira_sin_borrarlo(sesion, pendientes):
    e = pendientes[0]
    revision.aprobar(sesion, e, "Benjamín")
    revision.descartar(sesion, e, "Iván", "el contexto no se entiende")
    assert e.estado == "retirado" and e.motivo_descarte == "revisión: el contexto no se entiende"


def test_la_ficha_muestra_todo_lo_que_hay_que_revisar(pendientes):
    texto = revision.ficha(pendientes[0])
    for parte in ("ENUNCIADO", "RESPUESTA", "SOLUCIÓN", "PISTAS", "ERRORES COMUNES", "dudoso"):
        assert parte in texto


def test_la_linea_de_comandos_lista_los_pendientes(sesion, pendientes, capsys):
    revision._ejecutar(sesion, argparse.Namespace(orden="pendientes"))
    salida = capsys.readouterr().out
    assert "6 ejercicios esperan revisión." in salida and "4B-OA5" in salida


def test_la_planilla_exporta_los_pendientes_y_se_relee_igual(sesion, pendientes, tmp_path):
    filas = planilla.exportar(sesion)
    assert len(filas) == 6 and filas[0]["decision"] is None
    planilla.escribir(filas, tmp_path / "p.yaml")
    assert planilla.leer(tmp_path / "p.yaml") == filas
    assert len(planilla.exportar(sesion, ["4B-OA5"])) == 3


def test_aplicar_la_planilla_firma_con_el_nombre_de_quien_decide(sesion, pendientes):
    filas = planilla.exportar(sesion)
    filas[0].update(decision="aprobar", revisor="Benjamín Ayala")
    filas[1].update(
        decision="descartar",
        revisor="Iván Diaz",
        recomendacion_ia="descartar",
        comentario_ia="la pista 3 revela el resultado",
    )
    filas[2].update(decision="aprobar")  # sin revisor: no se aplica
    filas[3].update(decision="quizás", revisor="Iván Diaz")
    cuenta, avisos = planilla.aplicar(sesion, filas)
    assert cuenta["aprobados"] == 1 and cuenta["descartados"] == 1
    assert cuenta["sin decisión (no se tocan)"] == 2 and len(avisos) == 2
    primero, segundo = (sesion.get(Ejercicio, f["id"]) for f in filas[:2])
    assert (primero.estado, primero.revisado_por) == ("activo", "Benjamín Ayala")
    assert segundo.estado == "descartado"
    assert segundo.revisado_por == "Iván Diaz (con pre-revisión IA)"
    assert segundo.motivo_descarte == "revisión: la pista 3 revela el resultado"
    # Aplicarla de nuevo no cambia nada.
    cuenta, _ = planilla.aplicar(sesion, filas)
    assert cuenta["ya estaban activo"] == 1 and cuenta["ya estaban descartado"] == 1


def test_descartar_sin_motivo_no_se_aplica(sesion, pendientes):
    filas = planilla.exportar(sesion)[:1]
    filas[0].update(decision="descartar", revisor="Benjamín Ayala")
    cuenta, avisos = planilla.aplicar(sesion, filas)
    assert not cuenta["descartados"] and "motivo" in avisos[0]


# Los comandos no pierden trabajo ni ocultan fallas ---------------------------------------


def test_no_se_pisa_una_planilla_con_trabajo_de_una_persona(sesion, pendientes, tmp_path):
    ruta = tmp_path / "p.yaml"
    filas = planilla.exportar(sesion)
    planilla.escribir(filas, ruta)
    planilla.escribir(filas, ruta)  # sin nada escrito, se puede volver a exportar

    for campo in ("decision", "motivo", "revisor", "comentario_ia", "recomendacion_ia"):
        editadas = planilla.leer(ruta)
        editadas[0][campo] = "algo"
        planilla.escribir(editadas, ruta, forzar=True)
        antes = ruta.read_bytes()
        with pytest.raises(ValueError, match=filas[0]["id"][:8]):
            planilla.escribir(filas, ruta)
        assert ruta.read_bytes() == antes
        planilla.escribir(filas, ruta, forzar=True)

    with pytest.raises(ValueError, match="3 problemas"):
        planilla.escribir(filas[:3], ruta)


@pytest.fixture
def comando(sesion, monkeypatch, capsys):
    """Ejecuta `revision` como en la terminal. Devuelve (código de salida, lo que escribió)."""
    monkeypatch.setattr("tutor.db.SessionLocal", lambda: nullcontext(sesion))

    def ejecutar(*argumentos: str) -> tuple[int, str]:
        capsys.readouterr()
        try:
            revision.main(list(argumentos))
            codigo = 0
        except SystemExit as salida:
            codigo = salida.code
        return codigo, capsys.readouterr().out

    return ejecutar


def test_generar_sin_clave_termina_con_error(catalogo, comando, monkeypatch):
    monkeypatch.setattr("tutor.llm.adaptador.get_adaptador", lambda: AdaptadorLLM(None))
    codigo, salida = comando("generar")
    assert codigo == 1 and "no se generó nada" in salida


def test_una_unidad_que_no_existe_termina_con_error(catalogo, comando, monkeypatch, tmp_path):
    proveedor = simulador()
    monkeypatch.setattr("tutor.llm.adaptador.get_adaptador", lambda: _adaptador(proveedor))
    codigo, salida = comando("generar", "--unidades", "4B-OA3", "4B-OA99")
    assert codigo == 1 and "4B-OA99" in salida and "4B-OA3" not in salida
    assert not proveedor.solicitudes  # se revisa antes de gastar

    codigo, salida = comando("exportar", str(tmp_path / "p.yaml"), "--unidades", "4B-OA99")
    assert codigo == 1 and "4B-OA99" in salida
    assert not (tmp_path / "p.yaml").exists()


def test_generar_bien_termina_sin_error(catalogo, comando, monkeypatch):
    monkeypatch.setattr("tutor.llm.adaptador.get_adaptador", lambda: _adaptador(simulador()))
    codigo, salida = comando("generar", "--unidades", "4B-OA3")
    assert codigo == 0 and "(esperan revisión): 3" in salida


def test_aplicar_con_avisos_termina_con_error_y_aplica_lo_demas(
    sesion, pendientes, comando, tmp_path
):
    ruta = tmp_path / "p.yaml"
    filas = planilla.exportar(sesion)
    filas[0].update(decision="aprobar", revisor="Iván Diaz")
    filas[1].update(decision="aprobar")  # sin revisor
    planilla.escribir(filas, ruta)
    codigo, salida = comando("aplicar", str(ruta))
    assert codigo == 1 and "no revisor" in salida
    assert len(_llm(sesion, "activo")) == 1

    filas[1].update(revisor="Iván Diaz")
    planilla.escribir(filas, ruta, forzar=True)
    assert comando("aplicar", str(ruta))[0] == 0


def test_aplicar_una_planilla_que_no_existe_termina_con_error(comando, tmp_path):
    codigo, salida = comando("aplicar", str(tmp_path / "nada.yaml"))
    assert codigo == 1 and "nada.yaml" in salida


def test_exportar_una_planilla_llena_pide_forzar(sesion, pendientes, comando, tmp_path):
    ruta = tmp_path / "p.yaml"
    filas = planilla.exportar(sesion)
    filas[0].update(decision="aprobar")
    planilla.escribir(filas, ruta)
    codigo, salida = comando("exportar", str(ruta))
    assert codigo == 1 and "--forzar" in salida
    assert comando("exportar", str(ruta), "--forzar")[0] == 0
    assert planilla.leer(ruta)[0]["decision"] is None


# Pasos que el verificador no puede leer ------------------------------------------------------


def _con_unidades(n: int) -> EjercicioLLM:
    """La cuenta del paso 1 lleva unidades: el verificador no la puede leer."""
    ej = problema_dinero(n)
    primero = "3 cuadernos + 4 lápices = 9 útiles."
    return ej.model_copy(update={"solucion_referencia": [primero, *ej.solucion_referencia]})


def test_un_problema_con_pasos_sin_verificar_queda_dudoso_y_avisa(sesion, catalogo):
    proveedor = simulador(_con_unidades, triaje="ok")
    resultado = reponer_verbales(sesion, _adaptador(proveedor), random.Random(1), ["4B-OA3"])
    assert resultado.verificados == 3 and resultado.descartados == 0
    e = _llm(sesion, "verificado")[0]
    assert e.veredicto_triaje == "dudoso"
    assert "PASOS SIN VERIFICAR: 1" in revision.ficha(e)
    assert planilla.fila(e)["pasos_sin_verificar"] == [1]
    # El resultado ya se sabe: no se paga el triaje.
    assert all(s.esquema is EjercicioLLM for s in proveedor.solicitudes)


def test_la_ficha_no_avisa_si_todo_se_verifico(pendientes):
    assert "SIN VERIFICAR" not in revision.ficha(pendientes[0])
    assert planilla.fila(pendientes[0])["pasos_sin_verificar"] == []


def test_si_la_segunda_resolucion_no_responde_se_pospone_sin_descartar(sesion, catalogo):
    """Una caída del LLM no es un problema malo: descartarlo pondría la celda en descanso."""
    proveedor = simulador(problema_fracciones)
    original = proveedor._funcion

    def sin_segunda(solicitud):
        if solicitud.esquema is SolucionLLM:
            raise ErrorPermanente("caído")
        return original(solicitud)

    proveedor._funcion = sin_segunda
    resultado = reponer_verbales(sesion, _adaptador(proveedor), random.Random(1), ["4B-OA9"])
    assert resultado.pospuesto and resultado.descartados == 0
    assert _llm(sesion) == []


# Planificador (reposición automática) ---------------------------------------------------


def test_sin_minutos_configurados_no_se_programa_nada():
    from tutor import planificador

    assert planificador.iniciar() is None  # REPOSICION_MINUTOS = 0 por defecto


def test_si_otra_reposicion_tiene_el_candado_se_omite_la_pasada(motor):
    from sqlalchemy import text

    from tutor import planificador

    with motor.connect() as otra:
        otra.execute(text("SELECT pg_advisory_lock(:k)"), {"k": planificador.CANDADO})
        try:
            assert planificador.ciclo(AdaptadorLLM(None)) is False
        finally:
            otra.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": planificador.CANDADO})


# Celdas que fallan mucho --------------------------------------------------------------------


def test_una_celda_con_muchos_descartes_descansa_un_dia(sesion, catalogo):
    """Sin esto, una celda que el LLM no logra gastaría presupuesto en cada pasada."""
    malo = simulador(generar=lambda n: problema_dinero(n, paso_mal=True))
    adaptador = _adaptador(malo)
    primera = reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA7"])
    assert primera.descartados == 3 * 6  # 6 por nivel, aunque queden intentos en la pasada

    antes = len(malo.solicitudes)
    segunda = reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA7"])
    assert len(malo.solicitudes) == antes
    assert (segunda.verificados, segunda.descartados) == (0, 0)
    assert segunda.en_descanso == ["4B-OA7 N1", "4B-OA7 N2", "4B-OA7 N3"]

    for e in _llm(sesion, "descartado"):
        e.creado_en -= timedelta(hours=25)
    sesion.commit()
    assert reponer_verbales(sesion, adaptador, random.Random(1), ["4B-OA7"]).descartados == 18


def test_lo_que_descarta_el_revisor_no_pone_la_celda_en_descanso(sesion, catalogo):
    reponer_verbales(sesion, _adaptador(simulador()), random.Random(1), ["4B-OA7"])
    for e in _llm(sesion, "verificado"):
        e.estado, e.revisado_por, e.motivo_descarte = "descartado", "Revisor", "poco claro"
    sesion.commit()
    otra = simulador(generar=lambda n: problema_dinero(n + 20))
    resultado = reponer_verbales(sesion, _adaptador(otra), random.Random(1), ["4B-OA7"])
    assert resultado.verificados == 15 and resultado.en_descanso == []
