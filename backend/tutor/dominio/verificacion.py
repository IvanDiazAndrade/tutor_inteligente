"""Pipeline de verificación de ejercicios verbales generados por el LLM: capas 1 y 2
(modelo_dominio.md §8; AD-9). Funciones puras: reciben el ejercicio y devuelven el motivo del
descarte, o None si pasa.

Capa 1 (aritmética exacta): cada operación escrita en la solución se recalcula con fracciones
exactas; los números que usa tienen que salir del enunciado (enteros o separados en partes) o de
un paso anterior, y el resultado tiene que ser la respuesta final. Nada de floats: 0,1 + 0,2 da
exactamente 0,3.
Capa 2 (curricular y de forma): largo del enunciado, pregunta explícita, montos en pesos dentro
del rango del OA, pistas y retroalimentaciones que no revelan la respuesta, errores comunes
legibles y distintos de la respuesta.
"""

import re
from collections import defaultdict
from fractions import Fraction
from itertools import combinations
from typing import Any, Protocol

from tutor.dominio.corrector import FormatoInvalido, fraccion, numero
from tutor.dominio.plantillas.base import decimal_cl, miles
from tutor.mensajes import revela

# Número escrito como en Chile: 1.500 · 2,75 · 3/4 · 1 1/2 (el punto solo como separador de miles).
NUMERO = r"(?:\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?(?:\s\d+/\d+|/\d+)?)"
OPERADORES = "+-×:"
# Las piezas de un paso: números (no partes de otra cosa, como 12/5/2026), signos y palabras.
_PIEZA = re.compile(rf"(?<![\d,./])(?>{NUMERO})(?![\d/]|[.,]\d)|\S")
_ETIQUETA = re.compile(r"\bpaso\s+\d+\s*[:)-]", re.IGNORECASE)
_NUMERO = re.compile(rf"(?<![\d,./]){NUMERO}(?![\d/])")
_NATURAL = r"(?:\d{1,3}(?:\.\d{3})+|\d+)"
# "150 : 8 = 18 y sobran 6", "= 18, resto 6", "= 18 furgones llenos con un resto de 6".
_CON_RESTO = re.compile(
    rf"(?<![\d,./])({_NATURAL})\s*:\s*({_NATURAL})\s*=\s*({_NATURAL})(?![\d/]|[.,]\d)"
    r"[\s,;(]+(?:[a-záéíóúñ]+[\s,;(]+){0,5}?(?:sobran?|resto)"
    rf"\s*(?:es|de|:|=)?\s*({_NATURAL})(?![\d/]|[.,]\d)",
    re.IGNORECASE,
)
_MIXTO = re.compile(r"(?<![\d,./])(\d+)\s(\d+/[1-9]\d*)(?![\d/])")
# Números chicos que una solución puede usar sin que estén escritos ("la mitad" es : 2).
CONSTANTES = {Fraction(n) for n in range(13)} | {Fraction(10**k) for k in range(1, 4)}
MAX_PARTES = 8  # en que se separa un número; con más no es eso, y probarlas todas tardaría
MONEDA_EXTRANJERA = re.compile(r"d[óo]lar|euro|€|US\$|USD", re.IGNORECASE)


# Lo que hay a un lado de un "=": sus números y signos, y cuánto vale.
Lado = tuple[list[str], Fraction]


class EjercicioVerbal(Protocol):
    enunciado: str
    formato_respuesta: str
    respuesta_final: str
    solucion_referencia: list[str]
    errores_comunes: list[Any]  # objetos con .respuesta, .causa y .retroalimentacion
    pistas: list[str]


def normalizar(texto: str) -> str:
    """Sin signo peso ni "Paso 1:", y con los signos de operación de siempre: × para
    multiplicar, : para dividir y - para restar."""
    t = texto.replace("$", "").replace("−", "-").replace("–", "-").replace("÷", " : ")
    t = _ETIQUETA.sub("", t)
    return re.sub(r"(?<=[\d)])\s*[x·*×]\s*(?=[\d(])", " × ", t)


def valor(texto: str) -> Fraction:
    texto = texto.strip()
    return fraccion(texto) if "/" in texto else numero(texto)


def valores(texto: str) -> set[Fraction]:
    """Todos los números que aparecen en un texto."""
    encontrados = set()
    for n in _NUMERO.findall(normalizar(texto)):
        try:
            encontrados.add(valor(n))
        except (FormatoInvalido, ValueError):
            continue
    return encontrados


def _evaluar(fichas: list[str]) -> Fraction:
    """Expresión con + - × : y paréntesis, con la prioridad de siempre (recursivo descendente)."""
    posicion = 0

    def mirar() -> str | None:
        return fichas[posicion] if posicion < len(fichas) else None

    def tomar() -> str:
        nonlocal posicion
        posicion += 1
        return fichas[posicion - 1]

    def factor() -> Fraction:
        if mirar() == "(":
            tomar()
            v = expresion()
            if tomar() != ")":
                raise ValueError("paréntesis sin cerrar")
            return v
        return valor(tomar())

    def termino() -> Fraction:
        v = factor()
        while mirar() in ("×", ":"):
            if tomar() == "×":
                v *= factor()
            else:
                v /= factor()  # ZeroDivisionError si divide por 0
        return v

    def expresion() -> Fraction:
        v = termino()
        while mirar() in ("+", "-"):
            v = v + termino() if tomar() == "+" else v - termino()
        return v

    resultado = expresion()
    if posicion != len(fichas):
        raise ValueError("sobran fichas")
    return resultado


def _dividen(linea: str, i: int) -> bool:
    """Los dos puntos dividen con un espacio antes ("24 : 6") o pegados por ambos lados ("24:6").
    Si no, son puntuación: "Gasta en los 3: 24 + 6 = 30"."""
    antes, despues = linea[i - 1 : i], linea[i + 1 : i + 2]
    return (
        antes.isspace()
        or (antes.isdigit() or antes == ")")
        and (despues.isdigit() or despues == "(")
    )


def _lado(fichas: list[str]) -> Lado | None:
    """Un número o una cuenta con su valor, o None si no está completa o no se puede calcular."""
    while fichas.count("(") > fichas.count(")") and fichas[0] == "(":
        fichas = fichas[1:]  # "(12 + 3 = 15)": los paréntesis encierran toda la igualdad
    while fichas.count(")") > fichas.count("(") and fichas[-1] == ")":
        fichas = fichas[:-1]
    try:
        return fichas, _evaluar(fichas)
    except (FormatoInvalido, ValueError, ZeroDivisionError, IndexError, RecursionError):
        return None


def _elementos(linea: str) -> list[Lado | str | None]:
    """La línea como una secuencia de lados, signos "=" y None (texto, o un lado ilegible)."""
    elementos: list[Lado | str | None] = []
    fichas: list[str] = []

    def cerrar() -> None:
        nonlocal fichas
        if fichas:
            elementos.append(_lado(fichas))
        fichas = []

    for pieza in _PIEZA.finditer(linea):
        ficha = pieza.group()
        espera_numero = bool(fichas) and fichas[-1] in OPERADORES + "("
        if ficha == "=":
            cerrar()
            elementos.append("=")
        elif ficha[0].isdigit() or ficha == "(":
            if not espera_numero:
                cerrar()
            fichas.append(ficha)
        elif (
            ficha in "+-×"
            or (ficha == ")" and fichas)
            or (ficha == ":" and fichas and _dividen(linea, pieza.start()))
        ):
            fichas.append(ficha)  # si queda mal puesto ("kg + 4"), el lado no se podrá evaluar
        else:
            cerrar()
            elementos.append(None)
    cerrar()
    return elementos


def _lineas(texto: str) -> list[list[Lado | str | None]]:
    """Cada línea en sus elementos. Recorre el texto una sola vez: lo escribe el LLM, y con una
    expresión regular una suma muy larga tardaba un tiempo sin límite."""
    # "- 12 + 3 = 15": ese primer guion es una viñeta.
    return [_elementos(re.sub(r"^\s*-\s", "", linea)) for linea in normalizar(texto).splitlines()]


Operacion = tuple[str, Fraction, Fraction, list[Fraction]]


def _viene_de_otra_cuenta(texto: str, i: int) -> bool:
    """¿Lo que empieza en i es la continuación de "3 + ..."? Con o sin espacios, pero sin confundir
    el signo con una viñeta ("- 150 : 8") ni con puntuación ("Dividimos: 150 : 8")."""
    linea = texto[:i].rpartition("\n")[2].rstrip()
    antes = linea[:-1].rstrip()
    if linea.endswith(":"):
        return _dividen(texto, texto.rindex(":", 0, i)) and (
            antes.endswith(")") or antes[-1:].isdigit()
        )
    return linea.endswith(("+", "×")) or (linea.endswith("-") and antes != "")


def _divisiones_con_resto(texto: str) -> list[str | list[Operacion]]:
    """El texto, cortado en las divisiones con resto que trae. Cada una son dos operaciones: el
    cociente y el resto. Leída como una igualdad cualquiera, "150 : 8 = 18 y sobran 6" parecería
    un error, porque 150 : 8 es 18,75."""
    partes: list[str | list[Operacion]] = []
    desde = 0
    for m in _CON_RESTO.finditer(texto):
        dividendo, divisor, cociente, resto = (valor(g) for g in m.groups())
        if divisor == 0 or dividendo == cociente * divisor:
            continue  # es exacta: "sobran" habla de otra cosa
        if _viene_de_otra_cuenta(texto, m.start()):
            continue
        escrita, usados = f"{m[1]} : {m[2]}", [dividendo, divisor]
        partes += [
            texto[desde : m.start()],
            [
                (escrita, Fraction(dividendo // divisor), cociente, usados),
                (f"el resto de {escrita}", dividendo % divisor, resto, usados),
            ],
        ]
        desde = m.end()
    return [*partes, texto[desde:]]


def operaciones(texto: str) -> list[Operacion]:
    """Las igualdades con alguna cuenta de un texto: (expresión, valor calculado, valor escrito,
    operandos). Las que no se pueden leer se omiten (ver pasos_sin_verificar).

    Una cadena como "(4 + 6) × 3 = 10 × 3 = 30" es una sola operación: la primera cuenta, que
    tiene que valer lo mismo que todo lo demás."""
    encontradas: list[Operacion] = []
    for parte in _divisiones_con_resto(normalizar(texto)):
        if isinstance(parte, str):
            encontradas += _igualdades(parte)
        else:
            encontradas += parte
    return encontradas


def _igualdades(texto: str) -> list[Operacion]:
    encontradas = []
    for elementos in _lineas(texto):
        cadena: list[Lado] = []
        for i, elemento in enumerate([*elementos, None]):
            if isinstance(elemento, tuple) and (not cadena or elementos[i - 1] == "="):
                cadena.append(elemento)
                continue
            if elemento == "=" and cadena and elementos[i - 1] is not None:
                continue
            cuenta = next((lado for lado in cadena if len(lado[0]) > 1), None)
            if cuenta and len(cadena) > 1:
                fichas, calculado = cuenta
                escrito = next((v for _, v in cadena if v != calculado), calculado)
                expresion = " ".join(fichas).replace("( ", "(").replace(" )", ")")
                operandos = [valor(f) for f in fichas if f[0].isdigit()]
                encontradas.append((expresion, calculado, escrito, operandos))
            cadena = [elemento] if isinstance(elemento, tuple) else []
    return encontradas


def pasos_sin_verificar(solucion: list[str]) -> list[int]:
    """Los pasos (desde 1) con algún "=" que no se pudo comprobar: con unidades entremedio, una
    división por cero, dos números que no valen lo mismo... Pueden estar bien, pero los tiene
    que mirar una persona."""

    def comprobado(elementos: list, i: int) -> bool:
        izquierdo, derecho = elementos[i - 1 : i], elementos[i + 1 : i + 2]
        return bool(
            izquierdo
            and derecho
            and isinstance(izquierdo[0], tuple)
            and isinstance(derecho[0], tuple)
            and izquierdo[0][1] == derecho[0][1]
        )

    return [
        numero_paso
        for numero_paso, paso in enumerate(solucion, 1)
        if any(
            elemento == "=" and not comprobado(elementos, i)
            for parte in _divisiones_con_resto(normalizar(paso))
            if isinstance(parte, str)
            for elementos in _lineas(parte)
            for i, elemento in enumerate(elementos)
        )
    ]


def _partes_mixtas(enunciado: str) -> set[Fraction]:
    """El entero y la fracción de cada número mixto: "1 1/2" trae también un 1 y un 1/2."""
    return {valor(p) for m in _MIXTO.findall(enunciado) for p in m}


def _partes_distribuidas(solucion: list[str], numeros: set[Fraction]) -> set[Fraction]:
    """Los números que salen de separar uno de `numeros` para multiplicarlo o dividirlo por
    partes: 80 y 4 en "84 : 4 → 80 : 4 = 20 y 4 : 4 = 1".

    Solo valen si todas las partes se multiplican (o dividen) por lo mismo y juntas dan el número.
    Con una regla más amplia pasaría un dato inventado que después se "comprueba":
    "1.000 − 340 = 660" y "340 + 660 = 1.000"."""
    grupos: dict[tuple[str, Fraction], set[Fraction]] = defaultdict(set)
    for paso in solucion:
        for elementos in _lineas(normalizar(paso)):
            for elemento in elementos:
                if not isinstance(elemento, tuple):
                    continue
                fichas = elemento[0]
                for a, signo, b in zip(fichas, fichas[1:], fichas[2:], strict=False):
                    if signo in "×:" and a[0].isdigit() and b[0].isdigit():
                        grupos[signo, valor(b)].add(valor(a))
                        if signo == "×":
                            grupos[signo, valor(a)].add(valor(b))
    return {
        parte
        for partes in grupos.values()
        if len(partes) <= MAX_PARTES
        for cuantas in range(2, len(partes) + 1)
        for juntas in combinations(partes, cuantas)
        if sum(juntas) in numeros
        for parte in juntas
    }


def _escrito(v: Fraction) -> str:
    if v.denominator == 1:
        return miles(int(v))
    return decimal_cl(v) if (v * 1000).denominator == 1 else f"{v.numerator}/{v.denominator}"


def verificar_aritmetica(ej: EjercicioVerbal) -> str | None:
    """Capa 1. Devuelve el motivo del descarte, o None."""
    try:
        esperado = _respuesta(ej.respuesta_final, ej.formato_respuesta)
    except FormatoInvalido:
        return f"la respuesta final «{ej.respuesta_final}» no es un {ej.formato_respuesta}"
    pasos = [op for paso in ej.solucion_referencia for op in operaciones(paso)]
    if not pasos:
        return "la solución no tiene operaciones que se puedan verificar"
    datos = valores(ej.enunciado)
    disponibles = datos | CONSTANTES | _partes_mixtas(ej.enunciado)
    disponibles |= _partes_distribuidas(ej.solucion_referencia, datos)
    for expresion, calculado, escrito, operandos in pasos:
        if calculado != escrito:
            return f"paso aritmético incorrecto: {expresion} da {_escrito(calculado)}"
        for operando in operandos:
            if operando not in disponibles:
                return (
                    f"la solución usa el número {_escrito(operando)}, que no está en el enunciado"
                )
        disponibles.add(escrito)
    # La respuesta tiene que ser el resultado de una cuenta verificada (no siempre la última: a
    # veces la solución termina comprobando). Ya no basta con que esté escrita en el último
    # paso: así llegaron a pasar respuestas falsas ("= 9.130 … $84.120").
    if esperado not in {escrito for _, _, escrito, _ in pasos}:
        return "la respuesta final no es el resultado de la solución"
    return None


def _respuesta(texto: str, formato: str) -> Fraction:
    if formato == "fraccion":
        return fraccion(texto)
    if formato == "numerico":
        return numero(texto)
    raise FormatoInvalido(f"formato no admitido para un ejercicio verbal: {formato}")


def verificar_forma(ej: EjercicioVerbal, curso: int, rango: dict[str, Any]) -> str | None:
    """Capa 2. Devuelve el motivo del descarte, o None."""
    palabras = len(ej.enunciado.split())
    tope = 60 if curso == 4 else 80
    if palabras > tope:
        return f"el enunciado tiene {palabras} palabras (máximo {tope} en {curso}° básico)"
    if "?" not in ej.enunciado:
        return "el enunciado no hace una pregunta"
    if MONEDA_EXTRANJERA.search(ej.enunciado):
        return "el contexto usa una moneda que no es el peso chileno"
    montos = [valor(m) for m in re.findall(rf"\$\s?({NUMERO})", ej.enunciado)]
    minimo, maximo = rango.get("monto_min"), rango.get("monto_max")
    for monto in montos:
        if (minimo and monto < minimo) or (maximo and monto > maximo):
            return f"el monto ${_escrito(monto)} está fuera del rango del OA"
        if rango.get("multiplo_de") and monto % rango["multiplo_de"]:
            return f"el monto ${_escrito(monto)} no es múltiplo de {rango['multiplo_de']}"
    if len(ej.pistas) != 3:
        return "no trae exactamente 3 pistas"
    for i, pista in enumerate(ej.pistas, 1):
        if revela(pista, ej.respuesta_final, ej.enunciado):
            return f"la pista {i} revela la respuesta"
    esperado = _respuesta(ej.respuesta_final, ej.formato_respuesta)
    # Si la respuesta ya está en el enunciado, el niño que copia un dato sale correcto
    # (pasó con un vuelto que valía lo mismo que la manilla).
    if esperado in valores(ej.enunciado):
        return "la respuesta es un número que ya aparece en el enunciado"
    if not ej.errores_comunes:
        return "no trae errores comunes"
    for error in ej.errores_comunes:
        try:
            if _respuesta(error.respuesta, ej.formato_respuesta) == esperado:
                return f"el error común «{error.respuesta}» vale lo mismo que la respuesta"
        except FormatoInvalido:
            return f"el error común «{error.respuesta}» no se puede leer"
        if revela(error.retroalimentacion, ej.respuesta_final, ej.enunciado):
            return "una retroalimentación de error revela la respuesta"
    return None


def verificar(ej: EjercicioVerbal, curso: int, rango: dict[str, Any]) -> str | None:
    """Capas 1 y 2, en orden. El primer motivo de descarte, o None si el ejercicio pasa."""
    return verificar_aritmetica(ej) or verificar_forma(ej, curso, rango)


def respuesta_canonica(texto: str, formato: str) -> str:
    """Cómo se guarda la respuesta: sin $ ni puntos de miles (3800, 2,5) o la fracción tal
    cual (3/4, 1 1/2). Así el corrector no confunde "$3.800" con 3,8."""
    if formato == "numerico":
        return decimal_cl(numero(texto))
    return re.sub(r"\s*/\s*", "/", " ".join(texto.split()))
