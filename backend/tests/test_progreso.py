from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from tutor.config import get_settings
from tutor.motor import EstadoMotor, registrar_intento
from tutor.progreso import EstadoDominio, banda, estrellas, para_repasar, unidad_sugerida

AHORA = datetime(2026, 9, 29, 12, tzinfo=UTC)


@dataclass
class U:
    id: str
    curso: int
    orden: int


def dominio(indice: str, dias: int = 1, intentos: int = 5) -> EstadoDominio:
    return EstadoDominio(Decimal(indice), AHORA - timedelta(days=dias), intentos)


def test_bandas_con_los_umbrales_04_y_08():
    assert banda(Decimal("0.399"), 5) == "Empezando"
    assert banda(Decimal("0.4"), 5) == "Practicando"
    assert banda(Decimal("0.799"), 5) == "Practicando"
    assert banda(Decimal("0.8"), 5) == "Dominado"


def test_estrellas_cero_si_la_unidad_no_se_ha_iniciado():
    assert estrellas(None) == 0
    assert estrellas(dominio("0.2")) == 1
    assert estrellas(dominio("0.9")) == 3


def test_para_repasar_solo_con_avance_real_y_mas_de_21_dias():
    assert para_repasar(dominio("0.6", dias=22), AHORA)
    assert not para_repasar(dominio("0.6", dias=20), AHORA)
    # Una unidad apenas tocada no "se oxida": sigue pendiente, no para repasar.
    assert not para_repasar(dominio("0.3", dias=60), AHORA)


UNIDADES = [U("4B-OA1", 4, 1), U("4B-OA2", 4, 2), U("5B-OA1", 5, 1), U("5B-OA3", 5, 2)]


def test_sugerida_prioriza_la_unidad_para_repasar_mas_antigua():
    dominios = {"5B-OA1": dominio("0.7", dias=30), "5B-OA3": dominio("0.5", dias=25)}
    assert unidad_sugerida(UNIDADES, dominios, AHORA, curso=5).id == "5B-OA1"


def test_sugerida_luego_la_iniciada_con_menor_indice():
    dominios = {"5B-OA1": dominio("0.55"), "5B-OA3": dominio("0.3")}
    assert unidad_sugerida(UNIDADES, dominios, AHORA, curso=5).id == "5B-OA3"


def test_sugerida_nueva_es_la_siguiente_de_su_curso_no_de_uno_anterior():
    """Paso 3 de §5: las unidades de 4° sin iniciar no se sugieren a un estudiante de 5°."""
    dominios = {"5B-OA1": dominio("0.9")}
    assert unidad_sugerida(UNIDADES, dominios, AHORA, curso=5).id == "5B-OA3"


def test_sin_nada_que_sugerir():
    dominios = {u.id: dominio("0.9") for u in UNIDADES}
    assert unidad_sugerida(UNIDADES, dominios, AHORA, curso=5) is None


def test_dominado_exige_al_menos_5_intentos():
    assert banda(Decimal("0.875"), 2) == "Practicando"
    assert banda(Decimal("0.950"), 4) == "Practicando"
    assert banda(Decimal("0.875"), 5) == "Dominado"
    assert estrellas(dominio("0.875", intentos=2)) == 2


def test_un_solo_umbral_mueve_el_nivel_y_las_estrellas(monkeypatch):
    """Antes estaban repetidos: al cambiar uno, estrellas y niveles se desalineaban."""
    estado = EstadoMotor(indice=Decimal("0.85"), nivel=2, racha=2, intentos=10)
    assert registrar_intento(estado, True, 0, AHORA)[1] == "sube"
    assert banda(Decimal("0.88"), 10) == "Dominado"

    exigente = get_settings().model_copy(
        update={"motor_umbral_subir": Decimal("0.9"), "motor_umbral_bajar": Decimal("0.7")}
    )
    monkeypatch.setattr("tutor.motor.get_settings", lambda: exigente)
    monkeypatch.setattr("tutor.progreso.get_settings", lambda: exigente)
    assert registrar_intento(estado, True, 0, AHORA)[1] is None
    assert banda(Decimal("0.88"), 10) == "Practicando"
    assert banda(Decimal("0.69"), 10) == "Empezando"
    assert not para_repasar(dominio("0.69", dias=60), AHORA)


def test_la_sugerencia_y_el_repaso_usan_la_configuracion(monkeypatch):
    otros = get_settings().model_copy(
        update={"umbral_sugerencia": Decimal("0.5"), "dias_para_repasar": 10}
    )
    monkeypatch.setattr("tutor.progreso.get_settings", lambda: otros)
    assert para_repasar(dominio("0.6", dias=11), AHORA)
    dominios = {"5B-OA1": dominio("0.55")}
    assert unidad_sugerida(UNIDADES, dominios, AHORA, curso=5).id == "5B-OA3"
