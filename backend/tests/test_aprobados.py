"""Los problemas aprobados viajan en un archivo y se cargan en otra base (aprobados.py)."""

import random
from contextlib import nullcontext

import pytest
from sqlalchemy import select

from tests.test_llm import _adaptador
from tests.test_verbales import simulador
from tutor.catalogo import RUTA_POR_DEFECTO, cargar_catalogo, leer_catalogo
from tutor.dominio import aprobados, revision
from tutor.dominio.verbales import reponer_verbales
from tutor.modelos import Ejercicio


@pytest.fixture
def con_aprobados(sesion):
    """Dos problemas aprobados y uno que espera revisión."""
    cargar_catalogo(sesion, leer_catalogo(RUTA_POR_DEFECTO))
    sesion.commit()
    reponer_verbales(sesion, _adaptador(simulador()), random.Random(1), ["4B-OA3"])
    a, b, _ = revision.pendientes(sesion)
    revision.aprobar(sesion, a, "Benjamín Ayala (con pre-revisión IA)")
    revision.aprobar(sesion, b, "Ivan Diaz")
    return [a, b]


def _llm(sesion) -> list[Ejercicio]:
    return list(sesion.scalars(select(Ejercicio).where(Ejercicio.fuente == "llm")))


def test_exporta_solo_los_aprobados_con_su_firma(sesion, con_aprobados, tmp_path):
    filas = aprobados.exportar(sesion)
    assert {f["id"] for f in filas} == {str(e.id) for e in con_aprobados}
    assert {f["revisado_por"] for f in filas} == {
        "Benjamín Ayala (con pre-revisión IA)",
        "Ivan Diaz",
    }
    aprobados.escribir(filas, tmp_path / "a.yaml")
    assert aprobados.leer(tmp_path / "a.yaml") == filas


def test_importar_en_otra_base_los_deja_activos_con_el_mismo_id(sesion, con_aprobados):
    filas = aprobados.exportar(sesion)
    for e in _llm(sesion):
        sesion.delete(e)
    sesion.commit()
    assert aprobados.importar(sesion, filas) == 2
    cargados = _llm(sesion)
    assert {str(e.id) for e in cargados} == {f["id"] for f in filas}
    assert all(e.estado == "activo" and e.revisado_por and e.revisado_en for e in cargados)


def test_importar_de_nuevo_no_duplica_ni_reactiva_un_retirado(sesion, con_aprobados):
    filas = aprobados.exportar(sesion)
    assert aprobados.importar(sesion, filas) == 0
    revision.descartar(sesion, con_aprobados[0], "Ivan Diaz", "se retiró en producción")
    assert aprobados.importar(sesion, filas) == 0
    assert con_aprobados[0].estado == "retirado"


def test_sin_archivo_no_hay_nada_que_importar(tmp_path):
    assert aprobados.leer(tmp_path / "no-existe.yaml") == []


def test_el_archivo_del_repositorio_es_valido():
    filas = aprobados.leer()
    assert filas, "datos/verbales_aprobados.yaml debería traer los problemas aprobados"
    assert len({f["id"] for f in filas}) == len(filas)
    assert all(f["revisado_por"] for f in filas)


# No perder trabajo ni ocultar fallas ------------------------------------------------------


def test_exportar_no_borra_los_aprobados_que_ya_estan_en_el_archivo(
    sesion, con_aprobados, tmp_path
):
    """Caso real: exportar desde una base vacía dejó el archivo sin ningún problema."""
    ruta = tmp_path / "a.yaml"
    filas = aprobados.exportar(sesion)
    aprobados.escribir(filas, ruta)
    antes = ruta.read_bytes()

    with pytest.raises(ValueError, match="2 problemas"):
        aprobados.escribir([], ruta)
    # La misma cantidad tampoco basta: lo que importa es que no falte ninguno.
    with pytest.raises(ValueError, match=filas[0]["id"][:8]):
        aprobados.escribir([filas[1], {**filas[1], "id": "otro"}], ruta)
    assert ruta.read_bytes() == antes

    aprobados.escribir([], ruta, forzar=True)
    assert aprobados.leer(ruta) == []
    assert [x.name for x in tmp_path.iterdir()] == ["a.yaml"]  # sin temporales olvidados


def test_exportar_con_uno_nuevo_conserva_los_anteriores(sesion, con_aprobados, tmp_path):
    filas = aprobados.exportar(sesion)
    aprobados.escribir(filas[:1], tmp_path / "a.yaml")
    aprobados.escribir(filas, tmp_path / "a.yaml")
    assert aprobados.leer(tmp_path / "a.yaml") == filas


def test_no_se_pisa_un_archivo_que_no_se_puede_leer(tmp_path):
    ruta = tmp_path / "a.yaml"
    for contenido in ("ejercicios: [a medio editar", "otra cosa", ""):
        ruta.write_text(contenido, encoding="utf-8")
        with pytest.raises(ValueError, match="no se puede leer"):
            aprobados.escribir([], ruta)
        assert ruta.read_text(encoding="utf-8") == contenido


def test_si_la_escritura_falla_el_archivo_queda_como_estaba(tmp_path, monkeypatch):
    ruta = tmp_path / "a.yaml"
    aprobados.escribir([], ruta)
    antes = ruta.read_bytes()

    def sin_espacio(*_, **__):
        raise OSError("No queda espacio en el disco")

    monkeypatch.setattr("pathlib.Path.replace", sin_espacio)
    with pytest.raises(OSError):
        aprobados.escribir([{"id": "x"}], ruta)
    assert ruta.read_bytes() == antes and len(list(tmp_path.iterdir())) == 1


def test_el_comando_exportar_se_niega_y_con_forzar_reemplaza(
    sesion, con_aprobados, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr("tutor.db.SessionLocal", lambda: nullcontext(sesion))
    ruta = tmp_path / "a.yaml"
    aprobados.main(["exportar", "--archivo", str(ruta)])
    for e in con_aprobados:
        revision.descartar(sesion, e, "Ivan Diaz", "ya no va")

    with pytest.raises(SystemExit) as salida:
        aprobados.main(["exportar", "--archivo", str(ruta)])
    assert salida.value.code == 1 and "--forzar" in capsys.readouterr().out
    assert len(aprobados.leer(ruta)) == 2

    aprobados.main(["exportar", "--archivo", str(ruta), "--forzar"])
    assert aprobados.leer(ruta) == []


def test_importar_un_archivo_que_no_existe_termina_con_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as salida:
        aprobados.main(["importar", "--archivo", str(tmp_path / "no-existe.yaml")])
    assert salida.value.code == 1 and "no-existe.yaml" in capsys.readouterr().out
