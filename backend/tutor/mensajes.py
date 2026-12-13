"""Mensajes locales del tutor, sin LLM (modelo_pedagogico.md §3 y §7).

El refuerzo de una respuesta correcta siempre es local (la ruta correcta no llama al LLM).
La retroalimentación de error, las pistas y la re-explicación tienen aquí su versión local,
la que se usa cuando el LLM no está disponible o su texto no pasa los filtros (F6).
Las pistas, los mensajes de error y las re-explicaciones pasan por el filtro de no revelación antes
de salir (§6). No lo necesitan el refuerzo ni la explicación guiada: el ejercicio ya terminó.
"""

import logging
import random
import re
from fractions import Fraction
from typing import Any

from tutor.dominio import palabras
from tutor.dominio.columnas import con_bloque, separar_bloque
from tutor.dominio.corrector import FormatoInvalido, fraccion, numero
from tutor.dominio.plantillas import menciona

log = logging.getLogger("tutor.mensajes")

REFUERZOS = [
    "¡Muy bien! Lo lograste.",
    "¡Excelente! Vas muy bien.",
    "¡Eso es! Sigue así.",
    "¡Genial! Lo resolviste tú.",
    "¡Muy bien pensado!",
    "¡Correcto! Buen trabajo.",
]


def refuerzo(racha: int, subio_de_nivel: bool, azar: random.Random | None = None) -> str:
    """Refuerzo positivo con variante de logro (§3): el caso más frecuente, sin costo de API."""
    if subio_de_nivel:
        return "¡Subiste de nivel! Ahora vienen ejercicios un poco más desafiantes."
    if racha >= 3:
        return f"¡{racha} seguidas! {(azar or random).choice(REFUERZOS)}"
    return (azar or random).choice(REFUERZOS)


def forma_canonica(respuesta_final: str) -> str:
    """Cuando la respuesta es correcta pero escrita de otra forma (6/8 por 3/4). Se agrega
    después de corregir: ahí ya no revela nada."""
    return f"También puedes escribirla como {respuesta_final}."


def error_local(
    error_comun: dict[str, Any] | None, solucion: list[str], respuesta: str, enunciado: str = ""
) -> str:
    """Retroalimentación de error sin LLM (§7): la del patrón detectado si lo hubo; si no,
    el primer paso de la solución de referencia."""
    if error_comun:
        texto = f"Todavía no es. {error_comun['retroalimentacion']}"
    else:
        texto = f"Todavía no es. Revisa este paso: {solucion[0]}"
    return sin_revelar(texto, respuesta, enunciado)


def reexplicacion_local(pistas: list[str], respuesta: str, enunciado: str = "") -> str:
    """Respuesta a "No entiendo" sin LLM: vuelve a la estrategia (pista 1), sin revelar más."""
    return sin_revelar(f"Vamos más despacio. {pistas[0]}", respuesta, enunciado)


RESPALDO = "Revisa tu procedimiento paso a paso. ¡Tú puedes!"

# Números, fracciones y números mixtos que aparecen en un texto ("1 1/2", "6/8", "0,75", "12.500").
_CANTIDADES = re.compile(r"\d+\s+\d+\s*/\s*\d+|\d+\s*/\s*\d+|\d+(?:[.,]\d+)*")
# "2,5 es mayor que 2,2" ("1/3 < 5/9" ya lo atrapa menciona).
_COMPARACION = re.compile(
    r"\d[\d.,/ ]*\s*(?:es|son|va|queda)?\s*"
    r"(?:menor|mayor|mas grande|mas chic[oa]|igual)\s+(?:que|a)\s*\d"
)
# Ejercicios que piden escribir de otra forma la fracción que dan.
_PIDE_OTRA_FORMA = re.compile(r"\s*(?:amplifica|simplifica|escribe)\b")
# "7 decenas", "2 unidades de mil", "5 décimos": una cifra y su lugar en el número.
_LUGARES = {
    "unidad de mil": 3, "unidades de mil": 3, "decena de mil": 4, "decenas de mil": 4,
    "centena de mil": 5, "centenas de mil": 5, "unidad": 0, "unidades": 0, "decena": 1,
    "decenas": 1, "centena": 2, "centenas": 2, "decimo": -1, "decimos": -1, "decima": -1,
    "decimas": -1, "centesimo": -2, "centesimos": -2, "centesima": -2, "centesimas": -2,
    "milesimo": -3, "milesimos": -3, "milesima": -3, "milesimas": -3,
}  # fmt: skip
_CIFRA_Y_LUGAR = re.compile(rf"(?<![\d.,/])(\d+)\s+({'|'.join(_LUGARES)})\b")


def _por_lugares(texto: str) -> list[tuple[int, int]]:
    """Las cifras nombradas por su lugar: "7 decenas y 8 unidades" → [(7, 1), (8, 0)]."""
    encontradas = _CIFRA_Y_LUGAR.findall(palabras.sin_tildes(texto))
    return [(int(cifra), _LUGARES[lugar]) for cifra, lugar in encontradas]


def _ilegible(respuesta: str) -> bool:
    """Sin saber cuál es la respuesta no se puede asegurar que el texto no la diga."""
    log.error("El filtro no puede leer la respuesta %r: se usa el mensaje seguro.", respuesta)
    return True


# Palabras que un tutor no le dice a un niño (modelo_pedagogico.md §3), sin tildes.
_MAL_TONO = re.compile(
    r"\b(?:mal[oa]s?|reprob\w+|deberias\s+saber\w*|tont[oa]s?|burr[oa]s?|floj[oa]s?|inutil(?:es)?|"
    r"estupid[oa]s?|idiotas?)\b"
)
_ENLACE = re.compile(r"https?:|\bwww\.|[a-z]\w*\.(?:com|cl|org|net|io)\b")
MAX_CARACTERES = 400  # un mensaje del tutor son dos o tres frases


def fuera_de_tono(texto: str) -> bool:
    """¿El texto del LLM trata mal al niño, lo manda a otro sitio o es demasiado largo?"""
    plano = palabras.sin_tildes(texto)
    return (
        len(texto) > MAX_CARACTERES
        or _MAL_TONO.search(plano) is not None
        or _ENLACE.search(plano) is not None
    )


def revela(texto: str, respuesta: str, enunciado: str = "") -> bool:
    """¿El texto contiene la respuesta final, literal o en una forma equivalente aceptada?
    Filtro completo de no revelación (modelo_pedagogico.md §6; tarea 66).

    - Número: cualquier número de igual valor, en cifras ("1.200", "2,50") o en palabras
      ("mil doscientos", "dos coma cinco", "dos enteros y cinco décimas").
      También descompuesto por lugares ("3 decenas y 9 unidades").
    - Fracción: las fracciones, decimales y mixtos de igual valor (6/8, 0,75, "tres cuartos",
      "75 centésimos" revelan 3/4), pero no los enteros sueltos, que suelen ser operandos.
    - Comparar (<, =, >): el símbolo o la comparación dicha entre dos números ("2,5 es mayor
      que 2,2"), en cualquiera de los dos sentidos.
    - Ordenar: la secuencia completa en el orden pedido, aunque la separen comas o signos.

    Excepción: si el enunciado ya da el valor de la respuesta en otra forma ("Escribe 59/100
    como decimal", "Escribe con cifras: tres mil"), el ejercicio es de escritura y solo revela
    la forma pedida, también sin simplificar ("5/10" por 1/2); nombrar el dato del enunciado
    ("son 59 centésimos") no adelanta nada. Lo mismo con la fracción que se pide amplificar,
    simplificar o escribir como mixto o impropia: repetirla tal cual no revela.
    """
    if menciona(texto, respuesta):
        return True
    if respuesta in ("<", "=", ">"):
        return _COMPARACION.search(palabras.sin_tildes(texto)) is not None
    if ";" in respuesta:
        return _ordena(texto, respuesta)
    es_fraccion = "/" in respuesta
    try:
        esperado = fraccion(respuesta) if es_fraccion else numero(respuesta)
    except FormatoInvalido:
        return _ilegible(respuesta)
    de_escritura = bool(enunciado) and _dado_en_otra_forma(enunciado, esperado, respuesta)
    dato = _fraccion_por_reescribir(enunciado)
    for cantidad in _CANTIDADES.findall(texto):
        if es_fraccion and re.fullmatch(r"\d+", cantidad):
            continue  # en respuestas fraccionarias, un entero suelto suele ser un operando
        if de_escritura and _forma(cantidad) != _forma(respuesta):
            continue  # es el dato del enunciado, no la forma pedida
        if dato is not None and _sin_espacios(cantidad) == dato:
            continue
        try:
            valor = fraccion(cantidad) if "/" in cantidad else numero(cantidad, respuesta)
        except FormatoInvalido:
            continue
        if valor == esperado:
            return True
    if de_escritura:
        return False
    if (lugares := _por_lugares(texto)) and esperado == sum(
        cifra * Fraction(10) ** lugar for cifra, lugar in lugares
    ):
        return True
    return any(
        c.valor == esperado and not (es_fraccion and c.entero_suelto)
        for c in palabras.cantidades(texto)
    )


def _sin_espacios(cantidad: str) -> str:
    """ "5  1 / 2" → "5 1/2": la misma escritura, sin los espacios de más."""
    return " ".join(re.sub(r"\s*/\s*", "/", cantidad).split())


def _fraccion_por_reescribir(enunciado: str) -> str | None:
    """La fracción de "Simplifica 6/30" o "Escribe 5 1/2 como fracción impropia". None en los
    demás ejercicios: ahí, si un dato vale lo mismo que la respuesta, decirlo sí la revela."""
    if not _PIDE_OTRA_FORMA.match(enunciado.lower()):
        return None
    fracciones = [c for c in _CANTIDADES.findall(enunciado) if "/" in c]
    return _sin_espacios(fracciones[0]) if len(fracciones) == 1 else None


def _forma(escrito: str) -> str:
    return "fraccion" if "/" in escrito else "decimal" if "," in escrito else "entero"


def _dado_en_otra_forma(enunciado: str, esperado, respuesta: str) -> bool:
    """¿El enunciado trae el valor de la respuesta escrito de otra forma? Si lo trae en la misma
    ("tenía 12 y regaló 6", respuesta 6), es una coincidencia y el filtro sigue completo."""
    for cantidad in _CANTIDADES.findall(enunciado):
        try:
            valor = fraccion(cantidad) if "/" in cantidad else numero(cantidad)
        except FormatoInvalido:
            continue
        if valor == esperado and _forma(cantidad) != _forma(respuesta):
            return True
    return any(c.valor == esperado for c in palabras.cantidades(enunciado))


def _ordena(texto: str, respuesta: str) -> bool:
    """¿Aparecen todos los valores de la respuesta seguidos y en el orden pedido?"""
    try:
        pedidos = [fraccion(v) if "/" in v else numero(v) for v in respuesta.split(";")]
    except FormatoInvalido:
        return _ilegible(respuesta)
    vistos = []
    for cantidad in _CANTIDADES.findall(texto):
        try:
            vistos.append(fraccion(cantidad) if "/" in cantidad else numero(cantidad))
        except FormatoInvalido:
            continue
    n = len(pedidos)
    return any(vistos[i : i + n] == pedidos for i in range(len(vistos) - n + 1))


def _valores(texto: str) -> set:
    valores = set()
    for cantidad in _CANTIDADES.findall(texto):
        try:
            valores.add(fraccion(cantidad) if "/" in cantidad else numero(cantidad))
        except FormatoInvalido:
            continue
    return valores


def numeros_nuevos(texto: str, permitido: str) -> bool:
    """¿El texto trae números que no están en `permitido`? Una pista reformulada o una
    narración que inventa números puede adelantar pasos o cambiar la solución verificada.

    No son nuevas las partes de un número que ya está: el 6 y el 30 de 6/30, o las 7 decenas y
    8 unidades de 78. Las cifras por lugar tienen que salir todas de un mismo número: con 28 y
    10, "1 decena y 8 unidades" arma un 18 que nadie escribió. Con varias fracciones, en cambio,
    sus partes sí se rechazan: "suma 2 y 1" en 2/4 + 1/4 ya es el último paso."""
    lugares = _por_lugares(texto)
    if lugares and any(_contiene(valor, lugares) for valor in _valores(permitido)):
        texto = _CIFRA_Y_LUGAR.sub(" ", palabras.sin_tildes(texto))
    fracciones = [c for c in _CANTIDADES.findall(permitido) if "/" in c]
    partes = re.findall(r"\d+", fracciones[0]) if len(fracciones) == 1 else []
    return not _valores(texto) <= _valores(permitido) | {Fraction(int(p)) for p in partes}


def calcula_la_respuesta(texto: str, respuesta: str) -> bool:
    """¿El texto trae la respuesta decimal a la que solo le falta la coma (4898 por 48,98)? La
    pista 3 puede dejarlo ahí, pero un mensaje de error no. Con menos de tres cifras no se
    revisa: "5" y 0,5 coinciden por casualidad."""
    cifras = respuesta.replace(",", "").lstrip("0")
    if "," not in respuesta or not cifras.isdigit() or len(cifras) < 3:
        return False
    return Fraction(int(cifras)) in _valores(texto)


def _contiene(valor: Fraction, lugares: list[tuple[int, int]]) -> bool:
    """¿El número tiene cada cifra en su lugar? 78 tiene un 7 en las decenas."""
    return all(valor / Fraction(10) ** lugar // 1 % 10 == cifra for cifra, lugar in lugares)


def sin_revelar(texto: str, respuesta: str, enunciado: str = "") -> str:
    """Filtro de no revelación (§6, capa determinista): si el texto revela la respuesta final,
    se reemplaza por un mensaje seguro. En una pista con operación en columnas se revisa la
    frase y el bloque se conserva (se arma sin el resultado; ver dominio/columnas.py)."""
    frase, bloque = separar_bloque(texto)
    if bloque is None:
        return RESPALDO if revela(texto, respuesta, enunciado) else texto
    return con_bloque(RESPALDO if revela(frase, respuesta, enunciado) else frase, bloque)


def personalizar(texto: str, alias: str) -> str:
    """El LLM escribe {nombre}; el alias se inserta aquí, en el servidor y después del filtro,
    así nunca viaja al proveedor (estrategia_llm.md §4)."""
    return texto.replace("{nombre}", alias)
