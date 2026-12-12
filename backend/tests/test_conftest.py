"""Protecciones de la propia suite: qué base se puede borrar y de dónde sale la configuración."""

import psycopg
import pytest

from tests import conftest
from tutor.config import get_settings


def test_solo_se_recrea_una_base_de_pruebas():
    with pytest.raises(ValueError, match="_test"):
        conftest.exigir_base_de_pruebas("postgresql+psycopg://u:c@h/tutor")
    conftest.exigir_base_de_pruebas("postgresql+psycopg://u:c@h/tutor_test")


def _sin_base():
    raise psycopg.OperationalError("password authentication failed")


def test_en_ci_no_tener_base_es_una_falla(monkeypatch):
    monkeypatch.setattr(conftest, "_recrear_base", _sin_base)
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception, match="PostgreSQL"):
        conftest.preparar_base()


def test_fuera_de_ci_sin_base_se_omiten_las_pruebas(monkeypatch):
    monkeypatch.setattr(conftest, "_recrear_base", _sin_base)
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(pytest.skip.Exception, match="PostgreSQL"):
        conftest.preparar_base()


def test_la_configuracion_no_depende_del_entorno_local():
    ajustes = get_settings()
    assert ajustes.reposicion_minutos == 0
    assert ajustes.openai_api_key.get_secret_value() == ""
