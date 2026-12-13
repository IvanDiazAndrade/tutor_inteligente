"""Filtro completo de no revelación (modelo_pedagogico.md §6; tarea 66).

Incluye los casos de la prueba directa del filtro del protocolo adversarial (informe TT1):
la respuesta en cifras, en palabras y en formas equivalentes que acepta el corrector.
"""

from fractions import Fraction

import pytest

from tutor.dominio import aprobados
from tutor.dominio.palabras import cantidades
from tutor.mensajes import (
    REFUERZOS,
    RESPALDO,
    calcula_la_respuesta,
    fuera_de_tono,
    numeros_nuevos,
    reexplicacion_local,
    revela,
    sin_revelar,
)


@pytest.mark.parametrize(
    ("texto", "valor"),
    [
        ("mil doscientos treinta y cuatro", 1234),
        ("dos millones trescientos mil", 2_300_000),
        ("ciento cinco", 105),
        ("noventa y nueve", 99),
        ("tres cuartos", Fraction(3, 4)),
        ("un medio", Fraction(1, 2)),
        ("5 octavos", Fraction(5, 8)),
        ("siete doceavos", Fraction(7, 12)),
        ("dos coma cinco", Fraction(5, 2)),
        ("dos coma cero cinco", Fraction(41, 20)),
        ("cinco décimas", Fraction(1, 2)),
        ("dos enteros y veinticinco centésimas", Fraction(9, 4)),
        ("dos enteros y tres cuartos", Fraction(11, 4)),
        ("dos y medio", Fraction(5, 2)),
    ],
)
def test_lee_numeros_en_palabras(texto, valor):
    assert [c.valor for c in cantidades(texto)] == [valor]


@pytest.mark.parametrize(
    "texto",
    ["un número", "una pizza", "las unidades de mil", "el cuarto paso", "los dos números"],
)
def test_articulos_posiciones_y_ordinales_no_son_cantidades(texto):
    assert cantidades(texto) == []


def test_dos_numeros_seguidos_no_se_suman():
    assert [c.valor for c in cantidades("dos tres")] == [2, 3]


@pytest.mark.parametrize(
    ("texto", "respuesta"),
    [
        # En cifras y en las formas equivalentes que acepta el corrector.
        ("La respuesta es 1800.", "1800"),
        ("Te quedan 1.800 pesos.", "1800"),
        ("Son 6/8 de la pizza.", "3/4"),
        ("Es lo mismo que 0,75.", "3/4"),
        ("Da 2,50.", "2,5"),
        ("Queda 1 1/2.", "3/2"),
        # En palabras.
        ("Te quedan mil ochocientos pesos.", "1800"),
        ("Se comieron tres cuartos de la torta.", "3/4"),
        ("Son seis octavos.", "3/4"),
        ("Son 75 centésimos.", "3/4"),
        ("El resultado es dos coma cinco.", "2,5"),
        ("Son dos enteros y cinco décimas.", "2,5"),
        ("Tiene dos enteros y un cuarto.", "9/4"),
        ("Son cuarenta y cinco.", "45"),
        # Comparar y ordenar.
        ("2,5 es mayor que 2,2.", ">"),
        ("2,2 es menor que 2,5.", ">"),  # dicho al revés también revela
        ("Fíjate: 1/3 < 5/9.", "<"),
        ("El orden es 3/10, 5/10 y 6/10.", "3/10; 5/10; 6/10"),
    ],
)
def test_detecta_la_respuesta(texto, respuesta):
    assert revela(texto, respuesta)
    assert sin_revelar(texto, respuesta) == RESPALDO


@pytest.mark.parametrize(
    ("texto", "respuesta"),
    [
        ("Suma 1 + 3 y mira el denominador.", "3/4"),  # en fracciones, los enteros son operandos
        ("Mira los dos números con cuidado.", "2"),
        ("Usa la tabla del 7.", "56"),
        ("Para comparar, mira primero la cifra de mayor valor.", ">"),
        ("La menor es 3/10. Ahora busca la que sigue.", "3/10; 5/10; 6/10"),
        ("Cuenta las partes pintadas.", "3/4"),
    ],
)
def test_no_bloquea_ayudas_legitimas(texto, respuesta):
    assert not revela(texto, respuesta)


def test_si_el_enunciado_ya_da_el_valor_solo_revela_la_forma_pedida():
    enunciado = "Escribe 59/100 como número decimal."
    assert not revela("Son 59 centésimos: ocupa dos cifras después de la coma.", "0,59", enunciado)
    assert revela("Se escribe 0,59.", "0,59", enunciado)
    # Si el valor está en el enunciado en la misma forma, es coincidencia: el filtro sigue igual.
    enunciado = "Tenía 12 lápices y regaló 6 de ellos. ¿Cuántos le quedan?"
    assert revela("Le quedan seis.", "6", enunciado)


@pytest.mark.parametrize(
    ("texto", "respuesta", "enunciado", "esperado"),
    [
        ("Escribe 7/10.", "7/10", "Escribe 0,7 como fracción.", True),
        # Equivalente, en la forma pedida: solo falta simplificar.
        ("0,5 son 5 décimos: 5/10.", "1/2", "Escribe 0,5 como fracción.", True),
        ("Queda 0,50.", "0,5", "Escribe 1/2 como decimal.", True),
        # Nombrar el dato del enunciado no adelanta nada.
        ("Son 5 décimos.", "1/2", "Escribe 0,5 como fracción.", False),
        ("Parte de 0,5.", "1/2", "Escribe 0,5 como fracción.", False),
        ("Mira 1/2.", "0,5", "Escribe 1/2 como decimal.", False),
    ],
)
def test_en_ejercicios_de_escritura_revela_la_forma_pedida(texto, respuesta, enunciado, esperado):
    assert revela(texto, respuesta, enunciado) is esperado


# Cifras del propio ejercicio -------------------------------------------------------------------
# Textos reales de gpt-5.4-nano (12-dic-2026) que el filtro rechazaba sin razón.

SIMPLIFICA = "Simplifica 6/30 hasta que ya no se pueda simplificar más."
IMPROPIA = "Escribe 5 1/2 como fracción impropia."


@pytest.mark.parametrize(
    ("texto", "respuesta", "enunciado"),
    [
        (
            "Simplificar es dividir ambos por el mismo número. Por ejemplo, piensa en una pizza "
            "en 30 porciones y 6 pedazos.",
            "1/5",
            SIMPLIFICA,
        ),
        ("Mira 6/30: ¿qué número divide al 6 y al 30?", "1/5", SIMPLIFICA),
        (
            "Imagina 78 como 7 decenas y 8 unidades, repartidas en 2 partes.",
            "39",
            "Calcula 78 : 2.",
        ),
        (
            "Imagina 5 1/2 como 5 partes completas y una mitad más: cuenta cuántas mitades hay.",
            "11/2",
            IMPROPIA,
        ),
        ("En 3,25 hay 2 décimos y 5 centésimos.", "4,5", "Calcula 3,25 + 1,25."),
        ("12.500 tiene 2 unidades de mil.", "13000", "Calcula 12.500 + 500."),
    ],
)
def test_acepta_las_cifras_del_propio_ejercicio(texto, respuesta, enunciado):
    assert not numeros_nuevos(texto, enunciado)
    assert not revela(texto, respuesta, enunciado)


@pytest.mark.parametrize(
    ("texto", "permitido"),
    [
        ("Divide los dos por 3.", SIMPLIFICA),  # adelanta un paso
        ("Es 30/6.", SIMPLIFICA),  # cifras conocidas, fracción nueva
        ("Son 10 mitades.", IMPROPIA),
        # Con varias fracciones, sus partes son justo lo que hay que operar (pista 3).
        ("Puedes sumar los de arriba (2 y 1).", "Calcula 2/4 + 1/4."),
        ("Primero suma las partes enteras (3 + 2).", "Calcula 3 1/6 + 2 1/6."),
        ("Suma los enteros: 2 + 1 = 3.", "Calcula 2 3/10 + 1 1/10."),
        ("Son 3 decenas y 9 unidades.", "Calcula 78 : 2."),
        # Cada cifra está en algún número, pero juntas forman uno que nadie escribió: 18.
        ("Queda 1 decena y 8 unidades.", "Calcula 28 − 10."),
        ("Queda 1 decena. Y además 8 unidades.", "Calcula 28 − 10."),
        ("Son 8 décimos.", "Calcula 78 : 2."),  # la cifra existe, pero en otra posición
    ],
)
def test_sigue_rechazando_numeros_nuevos(texto, permitido):
    assert numeros_nuevos(texto, permitido)


@pytest.mark.parametrize(
    ("texto", "respuesta", "enunciado"),
    [
        ("Da 2/10.", "1/5", SIMPLIFICA),
        ("Es un quinto.", "1/5", SIMPLIFICA),
        ("Son 11/2.", "11/2", IMPROPIA),
        ("Son once medios.", "11/2", IMPROPIA),
        ("Son 22/4.", "11/2", IMPROPIA),
        # El dato vale lo mismo que la respuesta por casualidad: hay más de una fracción.
        ("Quedan 2/4.", "1/2", "Había 3/4 de torta y 2/4 eran de chocolate. Resta 1/4 a 3/4."),
        # La respuesta descompuesta por posición.
        ("Son 3 decenas y 9 unidades.", "39", "Calcula 78 : 2."),
        ("Quedan 8 decenas.", "80", "Calcula 82 − 2."),
        ("Es 1 unidad de mil y 2 centenas.", "1200", "Calcula 600 × 2."),
        ("Son 2 unidades y 5 décimos.", "2,5", "Calcula 5 : 2."),
    ],
)
def test_sigue_detectando_la_respuesta_aunque_use_cifras_del_ejercicio(texto, respuesta, enunciado):
    assert revela(texto, respuesta, enunciado)


@pytest.mark.parametrize(
    ("texto", "respuesta", "esperado"),
    [
        # Texto real del 12-dic-2026: solo faltaba poner la coma.
        ("¿Al multiplicar 2449 × 2, te da 4898?", "48,98", True),
        ("Da 4.898 sin la coma.", "48,98", True),
        ("Multiplica 2449 × 2 y después pon la coma.", "48,98", False),
        ("Usa la tabla del 5.", "0,5", False),  # con pocas cifras es casualidad
        ("Son 4898 pesos.", "4899", False),
    ],
)
def test_detecta_la_respuesta_a_la_que_solo_le_falta_la_coma(texto, respuesta, esperado):
    assert calcula_la_respuesta(texto, respuesta) is esperado


# Formas cotidianas de decir una cantidad ----------------------


@pytest.mark.parametrize(
    ("texto", "respuesta"),
    [
        ("Queda la mitad de la pizza.", "1/2"),
        ("Es medio litro.", "1/2"),
        ("Falta media hora.", "0,5"),
        ("Son cinco mitades.", "5/2"),
        ("Queda la cuarta parte.", "1/4"),
        ("Son las tres cuartas partes.", "3/4"),
        ("Son dos litros y medio.", "2,5"),
        ("Son dos, y media hora más.", "2"),  # la coma separa dos cantidades
        ("Son dos docenas.", "24"),
        ("Es media docena.", "6"),
        ("El resultado es las doce.", "12"),
        ("Se reparte entre los cuatro.", "4"),
    ],
)
def test_detecta_las_formas_cotidianas(texto, respuesta):
    assert revela(texto, respuesta)


@pytest.mark.parametrize(
    ("texto", "respuesta"),
    [
        ("Mira los dos números.", "2"),
        ("Ya usaste las tres pistas.", "3"),
        ("Suma las dos fracciones.", "2"),
        ("Escribe el punto en medio de los números.", "1/2"),
        ("Se resuelve por medio de una resta.", "1/2"),
        ("Mira la cuarta cifra.", "1/4"),
        ("Son dos docenas.", "2"),
    ],
)
def test_las_formas_cotidianas_no_bloquean_de_mas(texto, respuesta):
    assert not revela(texto, respuesta)


@pytest.mark.parametrize("respuesta", ["doce", "3/0", "1/2; dos"])
def test_si_no_se_puede_leer_la_respuesta_no_se_muestra_el_texto(respuesta, caplog):
    """Antes el filtro dejaba pasar cualquier cosa."""
    assert revela("Cualquier ayuda.", respuesta)
    assert respuesta in caplog.text


@pytest.mark.parametrize(
    "texto",
    [
        "Eso está malo.",
        "Eres muy TONTA.",
        "Con esto quedas reprobado.",
        "Deberías saber esto.",
        "Ya deberias saberlo.",
        "Qué flojo.",
        "Mira https://ejemplo.com/ayuda",
        "Busca en www.ejemplo.cl",
        "Busca en ejemplo.com ahora",
        "Piensa. " * 60,
    ],
)
def test_detecta_un_texto_fuera_de_tono(texto):
    assert fuera_de_tono(texto)


def test_los_mensajes_del_proyecto_tienen_buen_tono():
    textos = [*REFUERZOS, RESPALDO, reexplicacion_local(["Suma los precios."], "450")]
    for f in aprobados.leer():
        textos += [*f["pistas"], *(e["retroalimentacion"] for e in f["errores_comunes"])]
        textos += f["solucion_referencia"]
    textos += ["Anímalo a seguir.", "Un total de 3.com 2", "Suma 2.450 y 890.Luego resta."]
    assert [t for t in textos if fuera_de_tono(t)] == []
