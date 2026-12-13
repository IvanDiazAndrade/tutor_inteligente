"""Servir y resolver ejercicios: flujos F1, F2, F3 y RF-P7 (docs/diagramas_secuencia.md).

Reúne el banco (F1), el corrector (AD-2), el motor adaptativo y la gamificación. El LLM solo
redacta: la corrección, los puntos y el índice ya están decididos antes de llamarlo. Todo texto
del LLM pasa por los filtros deterministas (§6 de modelo_pedagogico.md) antes de personalizarse
con el alias; si falta la clave, falla o se filtra, se usa el mensaje local (F6).

Orden de cada operación con el LLM: bloquear el ejercicio servido, hacer todos los cambios,
preparar la respuesta con el mensaje local y recién entonces llamar. El adaptador confirma antes
de llamar, así que durante la espera no se retienen ni la conexión ni el bloqueo. Al volver solo
se reemplaza el texto, sin leer la base: el perfil pudo borrarse mientras tanto.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tutor import idempotencia, mensajes
from tutor.config import get_settings
from tutor.dominio.banco import NIVELES
from tutor.dominio.columnas import con_bloque, separar_bloque
from tutor.dominio.corrector import corregir
from tutor.esquemas import (
    EjercicioParaEstudiante,
    ExplicacionGuiada,
    Mensaje,
    PistaTutor,
    RespuestaTutor,
)
from tutor.gamificacion import puntos_por
from tutor.llm.adaptador import AdaptadorLLM, ContextoEjercicio, ContextoError, ContextoPista
from tutor.modelos import (
    DominioOA,
    Ejercicio,
    EjercicioServido,
    Estudiante,
    EventoFiltro,
    Intento,
    LlamadaLLM,
    Sesion,
    Unidad,
)
from tutor.motor import ESTADO_INICIAL, EstadoMotor, registrar_intento
from tutor.progreso import banda

log = logging.getLogger(__name__)


class NoEncontrado(Exception):
    pass


class SinEjercicios(Exception):
    """La unidad no tiene ejercicios activos en ningún nivel (la repone F5)."""


class NoPermitido(Exception):
    """La acción no corresponde al estado del ejercicio (p. ej., ya resuelto)."""


# LLM: contexto y filtros --------------------------------------------------------------------


def _contexto(sesion: Session, estudiante: Estudiante, ejercicio: Ejercicio) -> dict:
    """Solo contenido matemático y variables pedagógicas: nada que identifique al niño."""
    dominio = _dominio(sesion, estudiante, ejercicio.unidad_id)
    return dict(
        curso=sesion.get(Unidad, ejercicio.unidad_id).curso,
        enunciado=ejercicio.enunciado,
        solucion=list(ejercicio.solucion_referencia),
        banda=banda(dominio.indice, dominio.intentos_en_unidad),
        racha=dominio.racha_correctas,
    )


class _Filtro:
    """Filtro para el adaptador: lo rechazado se registra (evento_filtro) y no se muestra. El
    tono se revisa siempre, sea cual sea la operación."""

    def __init__(
        self,
        sesion: Session,
        servido: EjercicioServido,
        operacion: str,
        rechaza: Callable[[str], bool],
    ):
        self._sesion, self._servido_id, self._operacion = sesion, servido.id, operacion
        self._rechaza = rechaza
        self.rechazo = False

    def __call__(self, texto: str) -> bool:
        if self._rechaza(texto) or mensajes.fuera_de_tono(texto):
            self.rechazo = True
            self._sesion.add(
                EventoFiltro(
                    ejercicio_servido_id=self._servido_id,
                    operacion=self._operacion,
                    texto_bloqueado=texto,
                )
            )
            return False
        return True

    def degradado(self, texto: object | None) -> bool:
        """Sin texto porque el LLM falló. Si respondió y se descartó, el tutor no está en modo
        local: avisarlo confundiría al niño."""
        return texto is None and not self.rechazo


def _habilitado(adaptador: AdaptadorLLM | None) -> bool:
    return adaptador is not None and adaptador.habilitado


def puede_usar_llm(sesion: Session, estudiante: Estudiante, adaptador: AdaptadorLLM | None) -> bool:
    """¿Hay LLM y al estudiante le queda cuota hoy? Sin ella, una sola persona tocando "No
    entiendo" podría gastar el presupuesto mensual de todos. Cuentan las llamadas que el
    proveedor respondió: una caída del servicio no le quita cuota al niño."""
    if not _habilitado(adaptador):
        return False
    ajustes = get_settings()
    hoy = datetime.now(ZoneInfo(ajustes.zona_horaria)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    usadas = sesion.scalar(
        select(func.count())
        .select_from(LlamadaLLM)
        .join(Sesion, Sesion.id == LlamadaLLM.sesion_id)
        .where(
            Sesion.estudiante_id == estudiante.id,
            LlamadaLLM.creado_en >= hoy,
            LlamadaLLM.tokens_entrada > 0,
        )
    )
    return usadas < ajustes.llm_cuota_diaria_estudiante


def _modo_local(sesion: Session, estudiante: Estudiante, adaptador: AdaptadorLLM | None) -> bool:
    """Para lo que se responde sin llamar al LLM: ¿estaría disponible para este niño?"""
    return not (puede_usar_llm(sesion, estudiante, adaptador) and adaptador.disponible(sesion))


# Servir (F1) -----------------------------------------------------------------------------


def _ultima_actividad(sesion: Session, practica: Sesion) -> datetime:
    """Lo último que hizo en la sesión: abrirla, recibir un ejercicio, terminarlo o responder."""
    servidos = EjercicioServido.sesion_id == practica.id
    vistos = sesion.execute(
        select(
            func.max(EjercicioServido.servido_en), func.max(EjercicioServido.terminado_en)
        ).where(servidos)
    ).one()
    respondido = sesion.scalar(
        select(func.max(Intento.creado_en)).join(EjercicioServido).where(servidos)
    )
    return max(m for m in (practica.inicio, *vistos, respondido) if m is not None)


def _sesion_abierta(sesion: Session, estudiante: Estudiante) -> Sesion:
    """La práctica en curso. La app no avisa cuando el niño la deja, así que tras un rato sin
    actividad se cierra aquí, con la hora de lo último que hizo, y empieza otra."""
    abierta = sesion.scalar(
        select(Sesion)
        .where(Sesion.estudiante_id == estudiante.id, Sesion.fin.is_(None))
        .order_by(Sesion.inicio.desc())
    )
    if abierta is not None:
        ultima = _ultima_actividad(sesion, abierta)
        limite = timedelta(minutes=get_settings().sesion_minutos_inactividad)
        if datetime.now(UTC) - ultima > limite:
            abierta.fin, abierta = ultima, None
    if abierta is None:
        abierta = Sesion(estudiante_id=estudiante.id)
        sesion.add(abierta)
        sesion.flush()
    return abierta


def _dominio(sesion: Session, estudiante: Estudiante, unidad_id: str) -> DominioOA:
    dominio = sesion.get(DominioOA, (estudiante.id, unidad_id))
    if dominio is None:
        # Arranque en frío (modelo_estudiante.md §4): nivel 2, índice 0,5.
        dominio = DominioOA(
            estudiante_id=estudiante.id,
            unidad_id=unidad_id,
            indice=ESTADO_INICIAL.indice,
            nivel_actual=ESTADO_INICIAL.nivel,
            racha_correctas=0,
            intentos_en_unidad=0,
        )
        sesion.add(dominio)
        sesion.flush()
    return dominio


def _elegir(
    sesion: Session, estudiante_id: uuid.UUID, unidad_id: str, nivel: int, excluir=None
) -> Ejercicio | None:
    """Un ejercicio activo no visto de la celda; si ya vio todos, el visto hace más tiempo
    (modelo_estudiante.md §7). Nunca un gold."""
    ultimo_visto = (
        select(func.max(EjercicioServido.servido_en))
        .where(
            EjercicioServido.estudiante_id == estudiante_id,
            EjercicioServido.ejercicio_id == Ejercicio.id,
        )
        .scalar_subquery()
    )
    consulta = (
        select(Ejercicio)
        .where(
            Ejercicio.unidad_id == unidad_id,
            Ejercicio.nivel == nivel,
            Ejercicio.estado == "activo",
            Ejercicio.fuente != "gold",
        )
        .order_by(ultimo_visto.asc().nulls_first(), func.random())
        .limit(1)
    )
    if excluir is not None:
        consulta = consulta.where(Ejercicio.id != excluir)
    return sesion.scalar(consulta)


def _elegir_cercano(
    sesion: Session, estudiante_id: uuid.UUID, unidad_id: str, nivel: int, excluir=None
) -> Ejercicio | None:
    """El ejercicio del nivel pedido o, si la celda está vacía, el del nivel más cercano (a igual
    distancia, el más fácil): subir de nivel nunca debe dejar al niño sin ejercicios."""
    for candidato in sorted(NIVELES, key=lambda n: (abs(n - nivel), n)):
        ejercicio = _elegir(sesion, estudiante_id, unidad_id, candidato, excluir)
        if ejercicio is not None:
            if candidato != nivel:
                log.warning(
                    "Celda sin ejercicios: %s nivel %s; se sirve nivel %s.",
                    unidad_id,
                    nivel,
                    candidato,
                )
            return ejercicio
    return None


def _para_estudiante(servido: EjercicioServido, ejercicio: Ejercicio, unidad: Unidad):
    return EjercicioParaEstudiante(
        servido_id=servido.id,
        unidad_id=unidad.id,
        unidad_descripcion=unidad.descripcion_ciudadana,
        nivel=servido.nivel,
        enunciado=ejercicio.enunciado,
        representacion=ejercicio.representacion,
        formato_respuesta=ejercicio.formato_respuesta,
        valores=ejercicio.regla_validacion.get("valores"),
        # Un problema verbal puede dar un entero o un mixto: se deja escribir cualquiera.
        entrada_mixta=ejercicio.regla_validacion.get("numeroMixto", False)
        or (ejercicio.fuente == "llm" and ejercicio.formato_respuesta == "fraccion"),
        pistas_restantes=get_settings().max_pistas - servido.pistas_usadas,
    )


def servir(sesion: Session, estudiante: Estudiante, unidad_id: str) -> EjercicioParaEstudiante:
    unidad = sesion.get(Unidad, unidad_id)
    if unidad is None or not unidad.activa or unidad.curso > estudiante.curso:
        raise NoEncontrado("Unidad no encontrada.")
    # De a uno por estudiante: dos toques a la vez crearían dos veces la sesión y el dominio. Es
    # un candado aparte y no la fila del estudiante, porque responder reserva primero el
    # ejercicio y después esa fila: en el orden contrario se trabarían entre sí.
    sesion.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(str(estudiante.id), 0))))
    practica = _sesion_abierta(sesion, estudiante)
    # "Otro ejercicio" o volver a elegir unidad: lo que quedó en curso pasa a abandonado,
    # sin penalizar el índice (sin respuesta no hay evidencia; modelo_pedagogico.md §2).
    sesion.execute(
        update(EjercicioServido)
        .where(
            EjercicioServido.estudiante_id == estudiante.id,
            EjercicioServido.estado == "en_curso",
        )
        .values(estado="abandonado", terminado_en=datetime.now(UTC))
    )
    nivel = _dominio(sesion, estudiante, unidad_id).nivel_actual
    ejercicio = _elegir_cercano(sesion, estudiante.id, unidad_id, nivel)
    if ejercicio is None:
        raise SinEjercicios("Todavía no hay ejercicios para esta unidad.")
    servido = EjercicioServido(
        sesion_id=practica.id,
        estudiante_id=estudiante.id,
        ejercicio_id=ejercicio.id,
        nivel=ejercicio.nivel,  # el que resuelve: de él salen los puntos
        pistas_usadas=0,
        fallos=0,
    )
    sesion.add(servido)
    sesion.commit()
    return _para_estudiante(servido, ejercicio, unidad)


# Responder (F2) --------------------------------------------------------------------------


def _bloquear_servido(
    sesion: Session, estudiante: Estudiante, servido_id: uuid.UUID
) -> EjercicioServido:
    """Bloquea la fila hasta el próximo commit: las peticiones simultáneas sobre un mismo
    ejercicio pasan de a una, y cada una ve lo que dejó la anterior."""
    servido = sesion.get(EjercicioServido, servido_id, with_for_update=True, populate_existing=True)
    if servido is None or servido.estudiante_id != estudiante.id:
        raise NoEncontrado("Ejercicio no encontrado.")
    return servido


def _exigir_en_curso(servido: EjercicioServido) -> None:
    """Va después de buscar la clave: reintentar la respuesta correcta no es un error."""
    if servido.estado != "en_curso":
        raise NoPermitido("Este ejercicio ya terminó.")


def responder(
    sesion: Session,
    estudiante: Estudiante,
    servido_id: uuid.UUID,
    respuesta: str,
    tiempo_segundos: int,
    adaptador: AdaptadorLLM | None = None,
    clave: str | None = None,
) -> RespuestaTutor:
    ajustes = get_settings()
    servido = _bloquear_servido(sesion, estudiante, servido_id)
    if guardada := idempotencia.buscar(sesion, servido_id, "respuestas", clave):
        return RespuestaTutor.model_validate(guardada)
    _exigir_en_curso(servido)
    ejercicio = sesion.get(Ejercicio, servido.ejercicio_id)
    resultado = corregir(respuesta, ejercicio)
    restantes = ajustes.max_pistas - servido.pistas_usadas

    if not resultado.cuenta_como_intento:
        return RespuestaTutor(
            resultado="formato_invalido",
            mensaje=resultado.mensaje,
            puntos=0,
            pistas_restantes=restantes,
            ofrece_resolver_juntos=servido.fallos >= ajustes.fallos_para_resolver_juntos,
            cambio_nivel=None,
            degradado=_modo_local(sesion, estudiante, adaptador),
        )

    ahora = datetime.now(UTC)
    correcta = resultado.estado == "correcta"
    insignia = None
    puntos = puntos_por(servido.nivel, servido.pistas_usadas) if correcta else 0
    sesion.add(
        Intento(
            ejercicio_servido_id=servido.id,
            estudiante_id=estudiante.id,
            respuesta=respuesta,
            es_correcta=correcta,
            pistas_usadas=servido.pistas_usadas,
            patron_error=resultado.error_comun["causa"] if resultado.error_comun else None,
            tiempo_segundos=tiempo_segundos,
            puntos=puntos,
        )
    )

    # Motor adaptativo: índice, racha y nivel de la unidad (modelo_estudiante.md §2-3).
    dominio = _dominio(sesion, estudiante, ejercicio.unidad_id)
    racha_previa = dominio.racha_correctas
    dominada_antes = banda(dominio.indice, dominio.intentos_en_unidad) == "Dominado"
    estado, cambio = registrar_intento(
        EstadoMotor(
            dominio.indice,
            dominio.nivel_actual,
            dominio.racha_correctas,
            dominio.intentos_en_unidad,
        ),
        correcta,
        servido.pistas_usadas,
        ahora,
    )
    dominio.indice = estado.indice
    dominio.nivel_actual = estado.nivel
    dominio.racha_correctas = estado.racha
    dominio.intentos_en_unidad = estado.intentos
    dominio.fecha_ultimo_intento = ahora

    if correcta:
        # El refuerzo es siempre local: la ruta correcta no gasta tokens (§3).
        servido.estado = "resuelto"
        servido.terminado_en = ahora
        # La suma la hace la base: dos peticiones a la vez no se pisan el total.
        estudiante.puntaje_total = Estudiante.puntaje_total + puntos
        practica = sesion.get(Sesion, servido.sesion_id)
        practica.puntaje_obtenido = Sesion.puntaje_obtenido + puntos
        mensaje = mensajes.refuerzo(estado.racha, cambio == "sube")
        if not dominada_antes and banda(estado.indice, estado.intentos) == "Dominado":
            # La unidad llega a 3 estrellas: insignia (CU-5). Se avisa una vez, al ganarla.
            insignia = sesion.get(Unidad, ejercicio.unidad_id).descripcion_ciudadana
            mensaje += " ¡Ganaste la insignia de esta unidad!"
        if resultado.forma_distinta:
            mensaje += " " + mensajes.forma_canonica(ejercicio.respuesta_final)
        mensaje += f" Ganaste {puntos} puntos."
    else:
        servido.fallos += 1
        mensaje = mensajes.error_local(
            resultado.error_comun,
            ejercicio.solucion_referencia,
            ejercicio.respuesta_final,
            ejercicio.enunciado,
        )
        mensaje = mensajes.personalizar(mensaje, estudiante.alias)
    salida = RespuestaTutor(
        resultado=resultado.estado,
        mensaje=mensaje,
        puntos=puntos,
        pistas_restantes=restantes,
        ofrece_resolver_juntos=(
            not correcta and servido.fallos >= ajustes.fallos_para_resolver_juntos
        ),
        cambio_nivel=cambio,
        insignia=insignia,
        # Tras un error, local hasta que responda el LLM (más abajo).
        degradado=not correcta or _modo_local(sesion, estudiante, adaptador),
    )
    idempotencia.guardar(sesion, servido_id, "respuestas", clave, salida)

    if not correcta and puede_usar_llm(sesion, estudiante, adaptador):
        alias = estudiante.alias
        ctx = ContextoError(
            # La racha va como estaba: el error ya la dejó en 0, y el prompt habla de la previa.
            **(_contexto(sesion, estudiante, ejercicio) | {"racha": racha_previa}),
            # Solo llega aquí una respuesta que el corrector leyó como número o fracción.
            respuesta_estudiante=respuesta.strip(),
            causa=resultado.error_comun["causa"] if resultado.error_comun else None,
            consejo=resultado.error_comun["retroalimentacion"] if resultado.error_comun else None,
            pistas_vistas=servido.pistas_usadas,
            fallos=servido.fallos,
        )
        aceptable = _Filtro(
            sesion,
            servido,
            "generarRetroalimentacion",
            lambda t: (
                mensajes.revela(t, ejercicio.respuesta_final, ejercicio.enunciado)
                or mensajes.calcula_la_respuesta(t, ejercicio.respuesta_final)
            ),
        )
        texto = adaptador.retroalimentacion(sesion, ctx, servido.sesion_id, aceptable)
        salida.degradado = aceptable.degradado(texto)
        if texto is not None:
            salida.mensaje = mensajes.personalizar(texto, alias)
        if not salida.degradado:
            idempotencia.reemplazar(sesion, servido_id, "respuestas", clave, salida)
    sesion.commit()
    return salida


# Pistas (F3) y "No entiendo" ---------------------------------------------------------------


def _pista_llm(
    sesion: Session,
    estudiante: Estudiante,
    servido: EjercicioServido,
    ejercicio: Ejercicio,
    adaptador: AdaptadorLLM | None,
    numero: int,
    simplificar: bool,
) -> tuple[str | None, bool]:
    """(texto, degradado). Reformula la pista `numero` del banco. Sin números nuevos (no adelanta
    pasos) y sin revelar la respuesta; si no pasa, None y se usa la pista del banco. Si la pista
    trae una operación en columnas, el LLM solo reformula la frase y el bloque se agrega tal cual,
    para que no se desalinee."""
    if not puede_usar_llm(sesion, estudiante, adaptador):
        return None, True
    vistas = [separar_bloque(p)[0] for p in ejercicio.pistas[:numero]]
    bloque = separar_bloque(ejercicio.pistas[numero - 1])[1]
    ctx = ContextoPista(
        **_contexto(sesion, estudiante, ejercicio),
        pista=vistas[-1],
        numero=numero,
        pistas_anteriores=vistas[:-1],
        simplificar=simplificar,
    )
    permitido = " ".join([ejercicio.enunciado, *vistas])
    aceptable = _Filtro(
        sesion,
        servido,
        "generarPista",
        lambda t: (
            mensajes.revela(t, ejercicio.respuesta_final, ejercicio.enunciado)
            or mensajes.numeros_nuevos(t, permitido)
        ),
    )
    texto = adaptador.pista(sesion, ctx, servido.sesion_id, aceptable)
    if texto is not None and bloque is not None:
        # En una sola línea: el primer salto de línea separa la frase del bloque.
        texto = con_bloque(" ".join(texto.split()), bloque)
    return texto, aceptable.degradado(texto)


def pedir_pista(
    sesion: Session,
    estudiante: Estudiante,
    servido_id: uuid.UUID,
    adaptador: AdaptadorLLM | None = None,
    clave: str | None = None,
) -> PistaTutor:
    ajustes = get_settings()
    servido = _bloquear_servido(sesion, estudiante, servido_id)
    if guardada := idempotencia.buscar(sesion, servido_id, "pistas", clave):
        return PistaTutor.model_validate(guardada)
    _exigir_en_curso(servido)
    if servido.pistas_usadas >= ajustes.max_pistas:
        raise NoPermitido("Ya usaste todas las pistas de este ejercicio.")
    ejercicio = sesion.get(Ejercicio, servido.ejercicio_id)
    servido.pistas_usadas += 1  # el descuento se aplica al responder (RF-G1, §1 del modelo)
    numero = servido.pistas_usadas
    alias = estudiante.alias

    def con_texto(texto: str) -> str:
        return f"Pista {numero}: {mensajes.personalizar(texto, alias)}"

    local = mensajes.sin_revelar(
        ejercicio.pistas[numero - 1], ejercicio.respuesta_final, ejercicio.enunciado
    )
    salida = PistaTutor(
        numero=numero,
        mensaje=con_texto(local),
        pistas_restantes=ajustes.max_pistas - numero,
        degradado=True,
    )
    idempotencia.guardar(sesion, servido_id, "pistas", clave, salida)
    texto, salida.degradado = _pista_llm(
        sesion, estudiante, servido, ejercicio, adaptador, numero, False
    )
    if texto is not None:
        salida.mensaje = con_texto(texto)
    if not salida.degradado:
        idempotencia.reemplazar(sesion, servido_id, "pistas", clave, salida)
    sesion.commit()
    return salida


def no_entiendo(
    sesion: Session,
    estudiante: Estudiante,
    servido_id: uuid.UUID,
    adaptador: AdaptadorLLM | None = None,
) -> Mensaje:
    """Re-explicación: no descuenta (pedir aclaración no es pedir ayuda extra). Explica más
    simple la última pista vista (o la estrategia, si aún no pidió pistas), sin avanzar."""
    servido = _bloquear_servido(sesion, estudiante, servido_id)
    _exigir_en_curso(servido)
    ejercicio = sesion.get(Ejercicio, servido.ejercicio_id)
    numero = max(servido.pistas_usadas, 1)
    alias = estudiante.alias
    local = mensajes.reexplicacion_local(
        ejercicio.pistas, ejercicio.respuesta_final, ejercicio.enunciado
    )
    # No cambia nada propio; los registros de la llamada los confirma el adaptador.
    texto, degradado = _pista_llm(sesion, estudiante, servido, ejercicio, adaptador, numero, True)
    return Mensaje(
        mensaje=mensajes.personalizar(local if texto is None else texto, alias),
        degradado=degradado,
    )


# Resolvamos juntos (RF-P7) -----------------------------------------------------------------


def resolver_juntos(
    sesion: Session,
    estudiante: Estudiante,
    servido_id: uuid.UUID,
    adaptador: AdaptadorLLM | None = None,
    clave: str | None = None,
) -> ExplicacionGuiada:
    """Tras N fallos: se narra la solución del ejercicio original (ahí sí puede verse su
    respuesta) y se sirve un análogo de la misma celda, que cuenta como intento normal. El
    original se cierra sin más penalización: los fallos ya movieron el índice."""
    ajustes = get_settings()
    servido = _bloquear_servido(sesion, estudiante, servido_id)
    if guardada := idempotencia.buscar(sesion, servido_id, "resolver-juntos", clave):
        return ExplicacionGuiada.model_validate(guardada)
    _exigir_en_curso(servido)
    if servido.fallos < ajustes.fallos_para_resolver_juntos:
        raise NoPermitido("Primero intenta resolverlo.")
    ejercicio = sesion.get(Ejercicio, servido.ejercicio_id)
    alias = estudiante.alias
    servido.estado = "explicado"
    servido.terminado_en = datetime.now(UTC)

    unidad = sesion.get(Unidad, ejercicio.unidad_id)
    nivel = _dominio(sesion, estudiante, unidad.id).nivel_actual
    analogo = _elegir_cercano(sesion, estudiante.id, unidad.id, nivel, excluir=ejercicio.id)
    para_estudiante = None
    if analogo is not None:
        nuevo = EjercicioServido(
            sesion_id=servido.sesion_id,
            estudiante_id=estudiante.id,
            ejercicio_id=analogo.id,
            nivel=analogo.nivel,
            pistas_usadas=0,
            fallos=0,
            analogo_de=servido.id,
        )
        sesion.add(nuevo)
        sesion.flush()
        para_estudiante = _para_estudiante(nuevo, analogo, unidad)
    salida = ExplicacionGuiada(
        pasos=[mensajes.personalizar(paso, alias) for paso in ejercicio.solucion_referencia],
        analogo=para_estudiante,
        degradado=True,
    )
    idempotencia.guardar(sesion, servido_id, "resolver-juntos", clave, salida)

    if puede_usar_llm(sesion, estudiante, adaptador):
        # La narración puede mostrar la respuesta, pero no inventar ni cambiar números.
        permitido = " ".join([ejercicio.enunciado, *ejercicio.solucion_referencia])
        aceptable = _Filtro(
            sesion,
            servido,
            "narrarExplicacionGuiada",
            lambda t: mensajes.numeros_nuevos(t, permitido),
        )
        ctx = ContextoEjercicio(**_contexto(sesion, estudiante, ejercicio))
        pasos = adaptador.explicacion_guiada(sesion, ctx, servido.sesion_id, aceptable)
        salida.degradado = aceptable.degradado(pasos)
        if pasos is not None:
            salida.pasos = [mensajes.personalizar(paso, alias) for paso in pasos]
        if not salida.degradado:
            idempotencia.reemplazar(sesion, servido_id, "resolver-juntos", clave, salida)
    sesion.commit()
    return salida
