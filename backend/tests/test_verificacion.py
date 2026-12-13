"""Capas 1 y 2 del pipeline de ejercicios verbales (modelo_dominio.md §8): funciones puras."""

import time
from types import SimpleNamespace

import pytest

from tutor.dominio import aprobados
from tutor.dominio.verificacion import (
    operaciones,
    pasos_sin_verificar,
    respuesta_canonica,
    verificar,
    verificar_aritmetica,
    verificar_forma,
)
from tutor.llm.adaptador import EjercicioLLM, ErrorComunLLM

RANGO_DINERO = {"monto_min": 100, "monto_max": 10000, "multiplo_de": 10}


def _ejercicio(**cambios) -> EjercicioLLM:
    """Un problema de dinero de 4° básico bien hecho; cada prueba cambia una sola cosa."""
    datos = dict(
        enunciado=(
            "Sofía compra un cuaderno de $1.200 y un lápiz de $350. Paga con $2.000. "
            "¿Cuánto dinero recibe de vuelto?"
        ),
        formato_respuesta="numerico",
        respuesta_final="$450",
        solucion_referencia=[
            "Primero se suma lo que gasta: 1.200 + 350 = 1.550.",
            "Después se resta del billete: 2.000 − 1.550 = 450.",
            "Sofía recibe $450 de vuelto.",
        ],
        errores_comunes=[
            ErrorComunLLM(
                respuesta="1.550",
                causa="respondió lo que gastó",
                retroalimentacion="Eso es lo que gastó. La pregunta es cuánto le devuelven.",
            ),
            ErrorComunLLM(
                respuesta="3.550",
                causa="sumó todo",
                retroalimentacion="El vuelto se calcula restando lo gastado.",
            ),
        ],
        pistas=[
            "Primero averigua cuánto gasta en total.",
            "Suma el precio del cuaderno y el del lápiz.",
            "Ahora resta ese total al dinero con que paga.",
        ],
    )
    datos.update(cambios)
    return EjercicioLLM(**datos)


def test_un_problema_bien_hecho_pasa_las_dos_capas():
    assert verificar(_ejercicio(), curso=4, rango=RANGO_DINERO) is None


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("1.200 + 350 = 1.550", True),
        ("0,1 + 0,2 = 0,3", True),  # exacto: nunca floats
        ("3/4 + 1/8 = 7/8", True),
        ("1 1/2 + 2/4 = 2", True),
        ("(1.200 + 800) × 2 = 4.000", True),
        ("1.200 + 800 × 2 = 2.800", True),  # prioridad de la multiplicación
        ("750 : 3 = 250", True),
        ("2.000 − 1.550 = 450", True),
        ("1.200 + 350 = 1.650", False),
        ("3/4 + 1/8 = 4/12", False),
    ],
)
def test_cada_operacion_se_recalcula_exacta(texto, esperado):
    [(_, calculado, escrito, _)] = operaciones(texto)
    assert (calculado == escrito) is esperado


def test_paso_aritmetico_incorrecto_se_descarta():
    pasos = ["1.200 + 350 = 1.650.", "2.000 − 1.650 = 350.", "Recibe $350."]
    motivo = verificar_aritmetica(_ejercicio(solucion_referencia=pasos, respuesta_final="350"))
    assert "paso aritmético incorrecto" in motivo


def test_un_numero_inventado_se_descarta():
    pasos = ["1.200 + 500 = 1.700.", "2.000 − 1.700 = 300.", "Recibe $300."]
    motivo = verificar_aritmetica(_ejercicio(solucion_referencia=pasos, respuesta_final="300"))
    assert "500" in motivo and "no está en el enunciado" in motivo


def test_la_respuesta_tiene_que_ser_el_resultado_de_la_solucion():
    motivo = verificar_aritmetica(_ejercicio(respuesta_final="$550"))
    assert motivo == "la respuesta final no es el resultado de la solución"


def test_no_basta_con_escribir_la_respuesta_en_el_ultimo_paso():
    # Caso real (08-dic-2026): la cuenta daba 450 y el último paso afirmaba otra cosa.
    motivo = verificar_aritmetica(
        _ejercicio(
            respuesta_final="$550",
            solucion_referencia=[
                "Primero se suma lo que gasta: 1.200 + 350 = 1.550.",
                "Después se resta del billete: 2.000 − 1.550 = 450.",
                "Entonces el vuelto es $550.",
            ],
        )
    )
    assert motivo == "la respuesta final no es el resultado de la solución"


def test_la_respuesta_puede_salir_de_un_paso_que_no_es_el_ultimo():
    pasos = [
        "Primero se suma lo que gasta: 1.200 + 350 = 1.550.",
        "Después se resta del billete: 2.000 − 1.550 = 450.",
        "Se comprueba: 450 + 1.550 = 2.000.",
    ]
    assert verificar_aritmetica(_ejercicio(solucion_referencia=pasos)) is None


def test_la_respuesta_no_puede_ser_un_dato_del_enunciado():
    # Caso real (revisión del 08-dic-2026): el vuelto valía lo mismo que la manilla, así que
    # el niño que copia el precio salía correcto.
    ej = _ejercicio(
        enunciado=(
            "Diego compra una bebida de $6.500 y una manilla de $1.750. Paga con $10.000. "
            "¿Cuánto dinero le devuelven?"
        ),
        respuesta_final="1750",
        solucion_referencia=["6.500 + 1.750 = 8.250.", "10.000 − 8.250 = 1.750."],
        errores_comunes=[
            ErrorComunLLM(
                respuesta="8.250", causa="respondió el gasto", retroalimentacion="Es lo que gastó."
            )
        ],
    )
    assert verificar_aritmetica(ej) is None
    assert verificar_forma(ej, 5, {}) == "la respuesta es un número que ya aparece en el enunciado"


def test_sin_operaciones_no_se_puede_verificar():
    pasos = ["Se suman los precios.", "Se resta del billete.", "Recibe $450."]
    motivo = verificar_aritmetica(_ejercicio(solucion_referencia=pasos))
    assert motivo == "la solución no tiene operaciones que se puedan verificar"


def test_problema_de_fracciones():
    ej = _ejercicio(
        enunciado="Ana comió 1/4 de una pizza y Luis 2/4. ¿Qué fracción comieron entre los dos?",
        formato_respuesta="fraccion",
        respuesta_final="3/4",
        solucion_referencia=["1/4 + 2/4 = 3/4.", "Entre los dos comieron 3/4."],
        errores_comunes=[
            ErrorComunLLM(
                respuesta="3/8",
                causa="sumó los denominadores",
                retroalimentacion="Con igual denominador, solo se suman los numeradores.",
            )
        ],
    )
    assert verificar(ej, curso=4, rango={}) is None


@pytest.mark.parametrize(
    ("cambio", "motivo"),
    [
        ({"pistas": ["Suma los precios.", "Recibe 450.", "Resta."]}, "la pista 2 revela"),
        ({"enunciado": "Sofía " * 61 + "¿cuánto? $1.200 $350 $2.000"}, "palabras"),
        (
            {"enunciado": "Sofía tiene $1.200, $350 y $2.000 dólares. Calcula el vuelto."},
            "no hace una pregunta",
        ),
        (
            {"enunciado": "Sofía paga $2.000 por $1.200 y $350 en dólares. ¿Cuánto vuelto?"},
            "moneda",
        ),
        (
            {"enunciado": "Un cuaderno de $1.200, un lápiz de $350; paga $20.000. ¿Vuelto?"},
            "fuera del rango",
        ),
        (
            {"enunciado": "Un cuaderno de $1.205, un lápiz de $345; paga $2.000. ¿Vuelto?"},
            "múltiplo de 10",
        ),
        (
            {
                "errores_comunes": [
                    ErrorComunLLM(respuesta="450", causa="-", retroalimentacion="Revisa.")
                ]
            },
            "vale lo mismo que la respuesta",
        ),
        (
            {
                "errores_comunes": [
                    ErrorComunLLM(
                        respuesta="1.550", causa="-", retroalimentacion="La respuesta es 450."
                    )
                ]
            },
            "retroalimentación de error revela",
        ),
    ],
)
def test_capa_de_forma(cambio, motivo):
    assert motivo in verificar_forma(_ejercicio(**cambio), curso=4, rango=RANGO_DINERO)


def test_la_respuesta_se_guarda_sin_signo_peso_ni_punto_de_miles():
    # Si se guardara "$3.800", el corrector leería 3.800 con tres decimales (3,8).
    assert respuesta_canonica("$3.800", "numerico") == "3800"
    assert respuesta_canonica("2,50", "numerico") == "2,5"
    assert respuesta_canonica("1  1 / 2", "fraccion") == "1 1/2"


# Leer bien los pasos ----------------------------------------


@pytest.mark.parametrize(
    ("texto", "calculado"),
    [
        ("Paso 1: 2.450 + 890 = 3.340", 3340),
        ("Paso 1 : 2.450 + 890 = 3.340", 3340),
        ("Paso 2:2.450 + 890 = 3.340", 3340),
        ("En el paso 2: 12 : 4 = 3", 3),
        ("Gasta en los 3: 24 + 6 = 30", 30),
        ("24 : 6 = 4", 4),
        ("24:6 = 4", 4),
        ("24 ÷ 6 = 4", 4),
        ("6500÷2 = 3250", 3250),
        ("(20 + 4):6 = 4", 4),
        ("$6.500:2 = $3.250", 3250),
    ],
)
def test_los_dos_puntos_solo_dividen_cuando_son_una_division(texto, calculado):
    [(_, valor, escrito, _)] = operaciones(texto)
    assert valor == escrito == calculado


def test_un_problema_con_pasos_numerados_no_se_descarta():
    pasos = ["Paso 1: 1.200 + 350 = 1.550.", "Paso 2: 2.000 − 1.550 = 450.", "Recibe $450."]
    assert verificar_aritmetica(_ejercicio(solucion_referencia=pasos)) is None


@pytest.mark.parametrize(
    ("texto", "expresion", "esperado"),
    [
        # Antes se leía "(4 + 6) × 3 = 10" y se descartaba un problema correcto.
        ("(4 + 6) × 3 = 10 × 3 = 30", "(4 + 6) × 3", 30),
        ("10.000 − 3 × 2.500 = 10.000 − 7.500 = $2.500", "10.000 - 3 × 2.500", 2500),
        ("3 = 1 + 2", "1 + 2", 3),
        ("(Gasta 12 + 3 = 15)", "12 + 3", 15),
        ("(12 + 3 = 15)", "12 + 3", 15),
        ("- 12 + 3 = 15", "12 + 3", 15),
        ("El día 4 12 + 3 = 15", "12 + 3", 15),
    ],
)
def test_una_cadena_de_igualdades_es_una_sola_cuenta(texto, expresion, esperado):
    [(leida, calculado, escrito, _)] = operaciones(texto)
    assert (leida, calculado, escrito) == (expresion, esperado, esperado)


@pytest.mark.parametrize(
    "texto",
    [
        "12 + 3 = 15 × 2 = 30",  # cada cuenta está bien, pero 12 + 3 no es 30
        "12 + 3 = 16 − 1 = 14",
        "12 + 3 = 16 − 2 = 15",  # el final coincide, lo de al medio no
        "12 + 3 = 14 + 1 = 15 = 16",
    ],
)
def test_una_cadena_con_una_parte_falsa_se_descarta(texto):
    [(_, calculado, escrito, _)] = operaciones(texto)
    assert calculado == 15 and escrito != 15


@pytest.mark.parametrize(
    "texto",
    [
        "1 + " * 5000 + "= 3 x",
        "12 : " * 5000,
        "3 = " * 5000,
        "9 : 2 = 4 a b c d " * 2000,  # casi una división con resto
        "9 : 2 = 4 y sobra 1. " * 3000,
        "".join(f"{n} × 7 = 1. " for n in range(13, 3000)),  # demasiadas partes
        "9 : " + " " * 20_000 + "2",
        "(" * 5000 + "1 + 1 = 2",
        "(" * 5000 + "1" + ")" * 5000 + " + 1 = 2",
        "=",
        "",
    ],
)
def test_un_texto_enorme_no_cuelga_la_reposicion(texto):
    """El texto lo escribe el LLM: con 400 sumandos, la lectura anterior no terminaba nunca."""
    inicio = time.monotonic()
    operaciones(texto)
    pasos_sin_verificar([texto])
    verificar_aritmetica(_ejercicio(solucion_referencia=[texto]))
    assert time.monotonic() - inicio < 3


@pytest.mark.parametrize(
    ("solucion", "esperado"),
    [
        (["3 kg + 4 kg = 9 kg", "2 + 2 = 4", "12 : 0 = 5"], [1, 3]),
        (["Primero se suma.", "Recibe $450 de vuelto."], []),  # sin cuentas no hay qué leer
        (["2 + 2 = 4 y 3 kg + 4 kg = 9 kg"], [1]),
        (["0 + 5 = 5 y 3 kg + 4 kg = 9 kg"], [1]),
        # Convertir un número también se comprueba, no solo las operaciones.
        (["3/4 = 9/12 y 1/3 = 4/12.", "3/5 = 0,6", "1 1/2 = 3/2 = 12/8", "3/4 + 1/4 = 1"], []),
        (["3/4 = 8/12"], [1]),
        (["3/4 + 1/4 = 4/4 = 1 litro."], []),
        (["3/4 + 1/8 = 6/8 + 1/8 = 7/8"], []),
        (["3 kg + 4 = 4", "4 = 4 + 3 kg", "= 5", "5 ="], [1, 2, 3, 4]),
        (["12 + 3 = 15 pesos", "Gasta $12 + $3 = $15."], []),
    ],
)
def test_pasos_sin_verificar(solucion, esperado):
    assert pasos_sin_verificar(solucion) == esperado


def test_los_problemas_aprobados_por_el_equipo_siguen_pasando():
    filas = aprobados.leer()
    assert len(filas) == 52
    for f in filas:
        ej = SimpleNamespace(**f)
        assert verificar_aritmetica(ej) is None, f["id"]
        assert pasos_sin_verificar(f["solucion_referencia"]) == [], f["id"]


# Cuentas bien hechas que se descartaban ------------------------------------------------------


def _resuelto(enunciado: str, respuesta: str, pasos: list[str], formato="numerico") -> EjercicioLLM:
    return _ejercicio(
        enunciado=enunciado,
        respuesta_final=respuesta,
        solucion_referencia=pasos,
        formato_respuesta=formato,
    )


FURGONES = "Van 150 personas y en cada furgón caben 8. ¿Cuántos furgones se necesitan?"
SILLAS = "Hay 84 sillas para 4 filas iguales. ¿Cuántas van en cada fila?"


@pytest.mark.parametrize(
    "ejercicio",
    [
        # División con resto.
        _resuelto(FURGONES, "19", ["150 : 8 = 18 y sobran 6.", "18 + 1 = 19."]),
        _resuelto(FURGONES, "6", ["150 : 8 = 18 y sobran 6.", "Sobran 6 personas."]),
        _resuelto(FURGONES, "18", ["150 : 8 = 18 con resto 6."]),
        _resuelto(FURGONES, "18", ["150 : 8 = 18, resto 6."]),
        _resuelto(FURGONES, "18", ["150 ÷ 8 = 18 (resto: 6)."]),
        _resuelto(FURGONES, "18", ["150 : 8 = 18 y el resto es 6."]),
        _resuelto(FURGONES, "18", ["150 : 8 = 18 furgones llenos, y sobran 6 personas."]),
        _resuelto(
            FURGONES,
            "19",
            ["150 : 8 = 18 y sobran 6 (18 × 8 = 144; 150 − 144 = 6).", "18 + 1 = 19."],
        ),
        # Un número del enunciado separado en partes.
        _resuelto(SILLAS, "21", ["80 : 4 = 20 y 4 : 4 = 1.", "20 + 1 = 21."]),
        # El dividendo puede salir de la misma frase.
        _resuelto(
            "Van 15 cursos de 10 y caben 8 por furgón. ¿Cuántos se llenan?",
            "18",
            ["15 × 10 = 150 y 150 : 8 = 18 furgones llenos y sobran 6."],
        ),
        _resuelto(
            "Se reparten 96 dulces entre 8 niños. ¿Cuántos recibe cada uno?",
            "12",
            ["Se descompone 96 en 80 + 16.", "80 : 8 = 10 y 16 : 8 = 2.", "10 + 2 = 12."],
        ),
        _resuelto(
            "Se reparten 52 dulces entre 4 niños. ¿Cuántos recibe cada uno?",
            "13",
            ["52 = 40 + 12.", "40 : 4 = 10 y 12 : 4 = 3.", "10 + 3 = 13."],
        ),
        _resuelto(
            "Un colegio tiene 24 cursos de 36 estudiantes. ¿Cuántos estudiantes hay?",
            "864",
            ["24 × 6 = 144.", "24 × 30 = 720.", "144 + 720 = 864."],
        ),
        _resuelto(
            "Una caja trae 213 clavos. ¿Cuántos hay en 3 cajas?",
            "639",
            ["200 × 3 = 600, 10 × 3 = 30 y 3 × 3 = 9.", "600 + 30 + 9 = 639."],
        ),
        # Las partes de un número mixto.
        _resuelto(
            "Caminó 1 1/2 km y después 2 3/4 km. ¿Cuánto caminó en total?",
            "4 1/4",
            ["1 + 2 = 3.", "1/2 + 3/4 = 2/4 + 3/4 = 5/4.", "3 + 5/4 = 4 1/4."],
            "fraccion",
        ),
    ],
)
def test_acepta_cuentas_bien_hechas(ejercicio):
    assert verificar_aritmetica(ejercicio) is None
    assert pasos_sin_verificar(ejercicio.solucion_referencia) == []


@pytest.mark.parametrize(
    ("enunciado", "respuesta", "pasos", "motivo"),
    [
        (FURGONES, "20", ["150 : 8 = 19 y sobran 6.", "19 + 1 = 20."], "150 : 8 da 18"),
        (FURGONES, "18", ["150 : 8 = 18 y sobran 4."], "el resto de 150 : 8 da 6"),
        (FURGONES, "17", ["150 : 8 = 17 y sobran 14."], "150 : 8 da 18"),
        (FURGONES, "18", ["150 : 8 = 18."], "paso aritmético incorrecto"),  # y el resto, ¿dónde?
        ("Reparte 12 entre 0.", "3", ["12 : 0 = 3 y sobran 1."], "no tiene operaciones"),
        # 80 es parte de 84 solo si también se usa el 4.
        (SILLAS, "20", ["80 : 4 = 20."], "usa el número 80"),
        (SILLAS, "15", ["60 : 4 = 15."], "usa el número 60"),
        (SILLAS, "21", ["80 : 4 = 20 y 4 : 2 = 2."], "usa el número 80"),  # no por lo mismo
        (SILLAS, "23,5", ["90 : 4 = 22,5 y 4 : 4 = 1."], "usa el número 90"),  # juntas dan 94
        # 90 + 4 no es 84.
        (SILLAS, "23", ["Se separa en 90 + 4.", "90 : 4 = 22,5."], "usa el número 90"),
        # Un dato inventado no pasa por "comprobarlo" después.
        (
            "Compra algo de $350 y paga $1.000. ¿Vuelto?",
            "660",
            ["1.000 − 340 = 660.", "Se comprueba: 340 + 660 = 1.000."],
            "el número 340",
        ),
        (
            "Compra algo de $350 y paga $1.000. ¿Vuelto?",
            "680",
            ["340 + 20 = 360.", "660 + 20 = 680."],
            "el número 340",
        ),
        (FURGONES, "18", ["3 + 150 : 8 = 18 y sobran 6."], "3 + 150 : 8 da 21,75"),
        # Quitarle 10 a un precio no es separarlo en partes.
        (
            "Compra algo de $350 y paga $1.000. ¿Vuelto?",
            "660",
            ["1.000 − 340 = 660."],
            "el número 340",
        ),
        (
            "Compra algo de $350 y paga $1.000. ¿Vuelto?",
            "650",
            ["340 + 20 = 360.", "360 − 10 = 350.", "1.000 − 350 = 650."],
            "el número 340",
        ),
    ],
)
def test_sigue_descartando_lo_que_esta_mal(enunciado, respuesta, pasos, motivo):
    assert motivo in verificar_aritmetica(_resuelto(enunciado, respuesta, pasos))


CON_RESTO = "150 : 8 = 18 y sobran 6"


@pytest.mark.parametrize(
    "antes",
    [
        "3 + ",
        "3+",
        "3 +  ",
        "3 −",
        "3 × ",
        "3×",
        "900 : ",
        "900:",
        "(3 + ",
        "(900 − 750) + ",
        "(9):",
    ],
)
def test_una_division_con_resto_dentro_de_otra_cuenta_se_descarta(antes):
    """Sin esto se ignoraría lo de antes: 3 + 150 : 8 no es 18."""
    ejercicio = _resuelto(FURGONES, "18", [f"{antes}{CON_RESTO}."])
    assert verificar_aritmetica(ejercicio) is not None


@pytest.mark.parametrize(
    "antes",
    ["", "- ", "  - ", "(", "Dividimos: ", "Dividimos : ", "Caben 8: ", "Paso 2: ", "Furgones\n- "],
)
def test_los_signos_que_son_puntuacion_no_descartan_una_division_con_resto(antes):
    ejercicio = _resuelto(FURGONES, "18", [f"{antes}{CON_RESTO}."])
    assert verificar_aritmetica(ejercicio) is None
    assert pasos_sin_verificar(ejercicio.solucion_referencia) == []


def test_una_division_exacta_seguida_de_otra_frase_no_es_una_con_resto():
    """ "Sobran" puede hablar de otra cosa: 80 : 4 no deja resto."""
    [(_, calculado, escrito, _)] = operaciones("80 : 4 = 20 y sobran 3 cajas de antes.")
    assert calculado == escrito == 20
