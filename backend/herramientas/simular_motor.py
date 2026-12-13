"""Calibración del motor adaptativo con estudiantes simulados (modelo_estudiante.md §9).

    cd backend
    python -m herramientas.simular_motor                       # los valores vigentes
    python -m herramientas.simular_motor --alfa 0.3            # con otro factor de aprendizaje
    python -m herramientas.simular_motor --minimo 1            # sin el mínimo de intentos
    python -m herramientas.simular_motor --supuesto base --semilla 2026

Usa el mismo código de la app (tutor/motor.py y tutor/progreso.py). No necesita base de datos ni
llama al LLM.

Es una reconstrucción del 13-dic-2026: el programa que produjo la Tabla 6.5 del informe no se
conservó. Sigue lo que describe la §6.6 (cuatro perfiles, 1.000 estudiantes por perfil, 40
ejercicios y siete criterios), pero el informe no detalla la habilidad de cada perfil ni el uso
de pistas: esos valores se eligieron aquí (PERFILES y SUPUESTOS). Por eso los resultados se
parecen a los de la tabla, pero no son idénticos.

Solo valida la coherencia interna del motor: el comportamiento de los estudiantes es un supuesto.
"""

import argparse
import math
import os
import random
import statistics
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from tutor.config import get_settings
from tutor.motor import ESTADO_INICIAL, EstadoMotor, registrar_intento
from tutor.progreso import EstadoDominio, banda, para_repasar

EJERCICIOS = 40
FECHA = datetime(2026, 3, 1, tzinfo=UTC)
NUNCA = EJERCICIOS + 1  # no llegó a "Dominado" en la simulación

# Habilidad según el número de ejercicio, en la misma escala que la dificultad de los niveles.
PERFILES: dict[str, Callable[[int], float]] = {
    "domina": lambda i: 3.0,
    "con dificultades": lambda i: -1.7,
    "progresa": lambda i: -1.5 + 3.5 * i / (EJERCICIOS - 1),
    "a ratos": lambda i: 0.2,
}
DISPERSION = 0.4  # cuánto varía la habilidad entre estudiantes de un mismo perfil
AYUDA_POR_PISTA = 0.2  # parte de lo que falta para acertar que aporta cada pista


@dataclass(frozen=True)
class Supuesto:
    dificultades: tuple[float, float, float] = (-1.5, 0, 1.5)  # niveles 1, 2 y 3
    pendiente: float = 1.7  # mientras mayor, más predecible es el acierto
    pide_pistas: float = 0.3  # cuánto recurre a las pistas cuando no sabe


SUPUESTOS = {
    "base": Supuesto(),
    "menos pistas": Supuesto(pide_pistas=0),
    "mas pistas": Supuesto(pide_pistas=0.6),
    "menos previsible": Supuesto(pendiente=1.2),
    "niveles parecidos": Supuesto(dificultades=(-1, 0, 1)),
}


@dataclass
class Trayectoria:
    """Lo que le pasó a un estudiante simulado."""

    final: EstadoMotor = ESTADO_INICIAL
    niveles: list[int] = field(default_factory=list)  # el de cada ejercicio que recibió
    cambios: int = 0
    llega_a_nivel_3: int = NUNCA  # tras cuántos intentos
    ve_dominado: int = NUNCA


def simular(perfil: str, s: Supuesto, azar: random.Random) -> Trayectoria:
    t = Trayectoria()
    propia = azar.gauss(0, DISPERSION)
    for i in range(EJERCICIOS):
        t.niveles.append(t.final.nivel)
        ventaja = PERFILES[perfil](i) + propia - s.dificultades[t.final.nivel - 1]
        acierto = 1 / (1 + math.exp(-s.pendiente * ventaja))
        pistas = 0
        if azar.random() < s.pide_pistas * (1 - acierto):
            pistas = azar.randint(1, 3)
            acierto += (1 - acierto) * AYUDA_POR_PISTA * pistas
        t.final, cambio = registrar_intento(t.final, azar.random() < acierto, pistas, FECHA)
        t.cambios += cambio is not None
        if t.final.nivel == 3:
            t.llega_a_nivel_3 = min(t.llega_a_nivel_3, i + 1)
        if banda(t.final.indice, t.final.intentos) == "Dominado":
            t.ve_dominado = min(t.ve_dominado, i + 1)
    return t


def _porcentaje(valores: list[bool]) -> float:
    return round(100 * sum(valores) / len(valores), 1)


def _sugiere_repasar(grupo: list[Trayectoria], dias: int) -> float:
    """Solo entre quienes tienen avance: una unidad apenas tocada no se marca (§5)."""
    umbral = get_settings().motor_umbral_bajar
    con_avance = [t.final for t in grupo if t.final.indice >= umbral]
    return _porcentaje(
        [
            para_repasar(EstadoDominio(e.indice, FECHA, e.intentos), FECHA + timedelta(days=dias))
            for e in con_avance
        ]
    )


def evaluar(nombre: str, estudiantes: int, semilla: int) -> tuple[list[tuple], dict[str, tuple]]:
    """Los siete criterios de la §6.6 (perfil, criterio, resultado, ¿cumple?) y, por perfil, el
    % que ve "Dominado" en sus primeros 4 intentos y la mediana del intento en que lo ve."""
    azar = random.Random(semilla)
    grupos = {
        p: [simular(p, SUPUESTOS[nombre], azar) for _ in range(estudiantes)] for p in PERFILES
    }
    domina, dificil, progresa, a_ratos = grupos.values()
    en_10 = _porcentaje([t.llega_a_nivel_3 <= 10 for t in domina])
    ultimos = _porcentaje([n == 3 for t in domina for n in t.niveles[-10:]])
    en_nivel_1 = _porcentaje([n == 1 for t in dificil for n in t.niveles[10:]])
    termina = _porcentaje([banda(t.final.indice, t.final.intentos) == "Dominado" for t in dificil])
    sube = statistics.mean(
        statistics.mean(t.niveles[-10:]) - statistics.mean(t.niveles[:10]) for t in progresa
    )
    tras_25, tras_15 = _sugiere_repasar(a_ratos, 25), _sugiere_repasar(a_ratos, 15)
    cambios = max(statistics.mean(t.cambios for t in g) * 20 / EJERCICIOS for g in grupos.values())
    criterios = [
        ("domina", "≥ 90 % llega al nivel 3 en 10 ejercicios", f"{en_10} %", en_10 >= 90),
        ("domina", "≥ 90 % de los últimos 10 son de nivel 3", f"{ultimos} %", ultimos >= 90),
        (
            "con dificultades",
            "≥ 70 % desde el 11.º son de nivel 1",
            f"{en_nivel_1} %",
            en_nivel_1 >= 70,
        ),
        ("con dificultades", "≤ 10 % termina como Dominado", f"{termina} %", termina <= 10),
        ("progresa", "el nivel medio sube ≥ 0,5", f"{sube:.2f}", sube >= 0.5),
        (
            "a ratos",
            "sugiere repasar tras 25 días, no tras 15",
            f"{tras_25} % y {tras_15} %",
            (tras_25, tras_15) == (100, 0),
        ),
        ("todos", "≤ 4 cambios de nivel cada 20", f"hasta {cambios:.2f}", cambios <= 4),
    ]
    dominado = {
        p: (
            _porcentaje([t.ve_dominado < 5 for t in g]),
            statistics.median(t.ve_dominado for t in g),
        )
        for p, g in grupos.items()
    }
    return criterios, dominado


def main(argumentos: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    analizador = argparse.ArgumentParser(prog="python -m herramientas.simular_motor")
    analizador.add_argument("--alfa", type=Decimal, help="factor de aprendizaje")
    analizador.add_argument("--minimo", type=int, help='intentos mínimos para "Dominado"')
    analizador.add_argument("--supuesto", choices=SUPUESTOS, help="uno solo (por defecto, todos)")
    analizador.add_argument("--estudiantes", type=int, default=1000, help="por perfil")
    analizador.add_argument("--semilla", type=int, default=71)
    args = analizador.parse_args(argumentos)

    # Por variable de entorno, como en el servidor: así las usan el motor y las bandas a la vez.
    if args.alfa is not None:
        os.environ["MOTOR_ALFA"] = str(args.alfa)
    if args.minimo is not None:
        os.environ["MOTOR_MIN_INTENTOS_DOMINADO"] = str(args.minimo)
    get_settings.cache_clear()
    a = get_settings()
    print(
        f"Factor de aprendizaje {a.motor_alfa} · mínimo para Dominado "
        f"{a.motor_min_intentos_dominado} · {args.estudiantes} estudiantes por perfil · "
        f"semilla {args.semilla}"
    )
    for nombre in [args.supuesto] if args.supuesto else SUPUESTOS:
        criterios, dominado = evaluar(nombre, args.estudiantes, args.semilla)
        print(f"\nSupuesto «{nombre}»: cumple {sum(c[3] for c in criterios)} de {len(criterios)}")
        for perfil, criterio, resultado, cumple in criterios:
            print(f"  {'Sí' if cumple else 'NO'}  {perfil:<17} {criterio:<42} {resultado}")
        print('  Ve "Dominado" en sus primeros 4 intentos · mediana del intento en que lo ve')
        for perfil, (antes, mediana) in dominado.items():
            cuando = "no lo ve" if mediana >= NUNCA else f"{mediana:g}.º"
            print(f"      {perfil:<17} {antes} % · {cuando}")


if __name__ == "__main__":
    main()
