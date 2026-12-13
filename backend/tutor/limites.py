"""Límites de intentos para ingresar y registrarse.

Las cuentas viven en la memoria del proceso: alcanza porque la API corre con un solo worker. Con
más de uno, cada worker llevaría la suya y el límite real se multiplicaría. Se pierden al
reiniciar, lo que solo le regala algunos intentos a quien esté probando contraseñas.
"""

import ipaddress
import logging
import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import HTTPException, Request, status

from tutor.config import get_settings

log = logging.getLogger(__name__)

DEMASIADOS = "Demasiados intentos. Espera unos minutos."


class LimiteVentana:
    """Hasta `maximo` intentos por clave en los últimos `segundos`. Lo rechazado no cuenta: quien
    insiste no alarga su propia espera."""

    CLAVES_ANTES_DE_LIMPIAR = 1000

    def __init__(self, maximo: int, segundos: int, reloj: Callable[[], float] = time.monotonic):
        self.maximo = maximo
        self.segundos = segundos
        self._reloj = reloj
        self._intentos: dict[str, deque[float]] = {}
        self._candado = threading.Lock()  # FastAPI atiende las rutas en varios hilos

    def __len__(self) -> int:
        return len(self._intentos)

    def permite(self, clave: str) -> bool:
        with self._candado:
            vencidos = self._reloj() - self.segundos
            if len(self._intentos) >= self.CLAVES_ANTES_DE_LIMPIAR:
                self._intentos = {c: i for c, i in self._intentos.items() if i[-1] > vencidos}
            intentos = self._intentos.setdefault(clave, deque())
            while intentos and intentos[0] <= vencidos:
                intentos.popleft()
            if len(intentos) >= self.maximo:
                return False
            intentos.append(self._reloj())
            return True

    def reiniciar(self) -> None:
        with self._candado:
            self._intentos.clear()


_a = get_settings()
INGRESO_POR_CORREO = LimiteVentana(_a.ingreso_max_por_correo, _a.ingreso_minutos * 60)
INGRESO_POR_IP = LimiteVentana(_a.ingreso_max_por_ip, _a.ingreso_minutos * 60)
REGISTRO_POR_IP = LimiteVentana(_a.registro_max_por_ip, _a.registro_minutos * 60)
_avisado = False


def reiniciar() -> None:
    """Para las pruebas."""
    global _avisado
    _avisado = False
    for limite in (INGRESO_POR_CORREO, INGRESO_POR_IP, REGISTRO_POR_IP):
        limite.reiniciar()


def _ip(peticion: Request) -> str | None:
    """La dirección del cliente, o None si no se puede saber.

    Detrás de un proxy, la conexión es siempre la del proxy: usarla pondría a todos los usuarios
    en una misma cuenta. Por eso, si se configuró la cabecera y no llega, no se limita por
    dirección. X-Forwarded-For no sirve: el cliente puede escribir lo que quiera en ella.
    """
    global _avisado
    cabecera = get_settings().ip_cabecera
    if not cabecera:
        return peticion.client.host if peticion.client else None
    try:
        return str(ipaddress.ip_address(peticion.headers.get(cabecera, "").strip()))
    except ValueError:
        if not _avisado:
            _avisado = True
            log.warning("No llega la cabecera %s: no se limita por dirección.", cabecera)
        return None


def _exigir(limite: LimiteVentana, clave: str | None) -> None:
    if clave is not None and not limite.permite(clave):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, DEMASIADOS)


def limitar_ingreso(peticion: Request, correo: str) -> None:
    """Se llama antes de verificar la contraseña. Primero la dirección: así, quien ya la agotó no
    gasta además los intentos del correo de otra persona."""
    _exigir(INGRESO_POR_IP, _ip(peticion))
    _exigir(INGRESO_POR_CORREO, correo.lower())


def limitar_registro(peticion: Request) -> None:
    _exigir(REGISTRO_POR_IP, _ip(peticion))
