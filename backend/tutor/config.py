"""Configuración leída de variables de entorno o del archivo .env (RNF-M1, RNF-S5)."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://tutor:tutor@127.0.0.1:5432/tutor"

    @field_validator("database_url")
    @classmethod
    def _con_psycopg(cls, url: str) -> str:
        """Render entrega postgres:// o postgresql://; SQLAlchemy necesita el driver psycopg 3."""
        for prefijo in ("postgres://", "postgresql://"):
            if url.startswith(prefijo):
                return "postgresql+psycopg://" + url.removeprefix(prefijo)
        return url

    # Sin valor por defecto: con uno público, cualquiera podría falsificar tokens. Lo exige la API
    # al arrancar (seguridad.exigir_secreto_seguro); los comandos del revisor no lo necesitan.
    jwt_secret: SecretStr = SecretStr("")
    # Vigencia de los tokens (RNF-S1: sesiones con expiración).
    jwt_minutos_apoderado: int = 24 * 60
    jwt_minutos_estudiante: int = 8 * 60
    # PIN del estudiante: bloqueo temporal tras varios fallos (diagramas_secuencia.md §2).
    pin_max_fallos: int = 5
    pin_minutos_bloqueo: int = 5  # el primero; cada bloqueo seguido dura el doble
    pin_max_duplicaciones: int = 6  # tope: 5 min · 2^6 = 5 h 20 min
    # Intentos de ingreso y registro del apoderado (limites.py).
    ingreso_max_por_correo: int = 10
    ingreso_max_por_ip: int = 30
    ingreso_minutos: int = 15
    registro_max_por_ip: int = 5
    registro_minutos: int = 60
    # Cabecera en que el proxy informa la dirección del cliente ("" = no hay proxy). En Render:
    # CF-Connecting-IP.
    ip_cabecera: str = ""
    # Estudiantes por cuenta (RF-A1, actualización 23-nov-2026: antes uno solo).
    max_estudiantes: int = 3
    # Motor adaptativo (modelo_estudiante.md §1-4). En configuración y no en código: se
    # calibran en TT2 con datos sintéticos (§9).
    motor_alfa: Decimal = Decimal("0.2")  # era 0,3; calibrado el 10-dic-2026 (§9)
    motor_alfa_sondeo: Decimal = Decimal("0.5")
    motor_intentos_sondeo: int = 3
    motor_umbral_subir: Decimal = Decimal("0.8")
    motor_umbral_bajar: Decimal = Decimal("0.4")
    motor_racha_subir: int = 3
    motor_descuento_pista: Decimal = Decimal("0.15")
    motor_piso_con_pistas: Decimal = Decimal("0.4")
    # Intentos antes de mostrar "Dominado": con alfa de sondeo, dos aciertos ya dan 0,875.
    motor_min_intentos_dominado: int = 5
    # Sugerencias (modelo_estudiante.md §5): unidad débil bajo este índice; repasar tras estos días.
    umbral_sugerencia: Decimal = Decimal("0.6")
    dias_para_repasar: int = 21
    # Sin actividad por más de este tiempo, la siguiente práctica es otra sesión.
    sesion_minutos_inactividad: int = 30
    # Reposición automática del banco (F5): cada cuántos minutos; 0 = no se programa (en
    # desarrollo y pruebas se repone a mano). En Render: 60.
    reposicion_minutos: int = 0
    # Panel del apoderado: semanas de lunes a domingo en hora de Chile.
    zona_horaria: str = "America/Santiago"
    # Política de intentos (modelo_pedagogico.md §5; RF-P7).
    max_pistas: int = 3
    fallos_para_resolver_juntos: int = 3
    # LLM (estrategia_llm.md). Sin OPENAI_API_KEY el tutor funciona con sus mensajes locales
    # (modo degradado F6), así que la app se puede usar y probar sin clave.
    openai_api_key: SecretStr = SecretStr("")

    @field_validator("openai_api_key")
    @classmethod
    def _sin_espacios(cls, clave: SecretStr) -> SecretStr:
        """Un espacio o salto de línea al pegarla en Render hace fallar todas las llamadas con
        un "Connection error" que no dice la causa (10-dic-2026)."""
        return SecretStr(clave.get_secret_value().strip())

    # Fijar aquí el snapshot exacto al configurar la cuenta (estrategia_llm.md §2).
    llm_modelo: str = "gpt-5.4-nano-2026-03-17"
    # Con el niño esperando: límite de cada intento y de todos juntos, incluidas las esperas.
    # El total deja margen dentro del ≤ 10 s p90 de RNF-R1 y bajo el límite de la app (20 s).
    llm_timeout_segundos: float = 5.0
    llm_presupuesto_segundos: float = 7.0
    llm_minimo_para_reintentar: float = 1.5  # con menos tiempo, se usa el mensaje local
    llm_reintentos: int = 2  # solo ante errores transitorios (timeout, 429, 5xx)
    llm_fallos_para_corte: int = 5  # circuit breaker: fallos seguidos antes de cortar
    llm_segundos_de_corte: int = 60
    # Pipeline de generación de ejercicios (corre fuera de línea, nadie espera la respuesta):
    # razona antes de responder, lo que en la prueba del 08-dic-2026 eliminó los errores de
    # cálculo de gpt-5.4-nano. "" para no razonar.
    llm_razonamiento_fuera_de_linea: str = "low"
    llm_timeout_fuera_de_linea: float = 90.0
    # Algunos modelos de razonamiento no aceptan temperatura: en ese caso, False.
    llm_usar_temperatura: bool = True
    # Tope mensual de gasto (stack_tecnologico.md §4): alerta al 80 %, corte al 100 %.
    llm_tope_usd: Decimal = Decimal("5")
    llm_alerta_fraccion: Decimal = Decimal("0.8")
    # Parte del tope que puede usar la generación de ejercicios: el resto queda para los niños.
    llm_tope_generacion_usd: Decimal = Decimal("2")
    # Llamadas respondidas por estudiante y día (hora de Chile); después, mensajes locales.
    llm_cuota_diaria_estudiante: int = 60
    # Problemas que el pipeline descarta en 24 h antes de dejar descansar una celda.
    llm_descartes_por_celda: int = 6
    # Precios de referencia por millón de tokens: verificar en la página oficial de OpenAI.
    llm_precio_entrada_usd_mtok: Decimal = Decimal("0.20")
    llm_precio_salida_usd_mtok: Decimal = Decimal("1.25")
    # Carpeta de las plantillas de prompts (RNF-M1: editables sin recompilar).
    prompts_dir: str = str(Path(__file__).resolve().parents[2] / "prompts")


@lru_cache
def get_settings() -> Settings:
    return Settings()
