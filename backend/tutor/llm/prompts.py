"""Plantillas de prompts versionadas fuera del código (RNF-M1; estrategia_llm.md §6).

Cada archivo de /prompts declara su versión en el comentario inicial ("version: retro-v2").
Esa versión se guarda en cada llamada (llamada_llm.version_prompt) para comparar la calidad
entre versiones durante la calibración (tarea 58).
"""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateError, meta

_VERSION = re.compile(r"version:\s*([\w.-]+)")


@dataclass(frozen=True)
class PromptVersionado:
    texto: str
    version: str


class RepositorioPrompts:
    def __init__(self, carpeta: str | Path):
        self.carpeta = Path(carpeta)
        # StrictUndefined: una variable que falte es un error, no un hueco silencioso en el prompt.
        self._entorno = Environment(
            loader=FileSystemLoader(self.carpeta),
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=False,
            autoescape=False,
        )

    @cache  # noqa: B019 — un repositorio por proceso; las plantillas no cambian en caliente
    def version(self, nombre: str) -> str:
        cabecera = (self.carpeta / f"{nombre}.jinja").read_text(encoding="utf-8")[:400]
        encontrada = _VERSION.search(cabecera)
        if not encontrada:
            raise ValueError(f"La plantilla {nombre} no declara su versión.")
        return encontrada.group(1)

    def error(self, nombre: str, variables: set[str]) -> str | None:
        """Qué le impide funcionar a la plantilla si recibe esas variables, o None. Mira el
        código y no el resultado, para revisar también las ramas que un ejemplo no recorre."""
        try:
            self._entorno.get_template(f"{nombre}.jinja")
            self.version(nombre)
            fuente = (self.carpeta / f"{nombre}.jinja").read_text(encoding="utf-8")
            usadas = meta.find_undeclared_variables(self._entorno.parse(fuente))
        except (TemplateError, ValueError, OSError) as e:
            return f"{nombre}: {type(e).__name__}: {e}"
        if sobran := sorted(usadas - variables):
            return f"{nombre}: usa variables que no recibe ({', '.join(sobran)})"
        return None

    def render(self, nombre: str, **variables: Any) -> PromptVersionado:
        texto = self._entorno.get_template(f"{nombre}.jinja").render(**variables).strip()
        return PromptVersionado(texto=texto, version=self.version(nombre))
