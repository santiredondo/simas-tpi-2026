"""Configuración de la aplicación, leída del entorno."""

import os
from datetime import timedelta
from decimal import Decimal

from dotenv import load_dotenv

# ENV_FILE permite apuntar a otro archivo de entorno (p. ej. .env.demo para la
# base de la defensa) sin tocar el .env de desarrollo.
load_dotenv(os.getenv("ENV_FILE") or None)


class Config:
    # ----- Sugerencia de reposición (ver docs/reposicion-diseno.md) -----
    # Días de historia de ventas que se analizan. 60 días (~2 meses) son
    # suficientes para estimar un ritmo de consumo estable sin arrastrar
    # estacionalidad vieja; más largo suaviza de más, más corto es puro ruido.
    REPOSICION_DIAS_ANALISIS = 60
    # Mínimo de días con historia para animarse a sugerir. Con menos de dos
    # semanas el desvío muestral es tan inestable que el stock de seguridad
    # sería un número inventado; se prefiere decir "datos insuficientes".
    REPOSICION_MIN_DIAS_HISTORIA = 14
    # Nivel de servicio 95 %: z = 1.65 de la normal estándar. Acepta quedarse
    # sin stock en ~1 de cada 20 ciclos de reposición; 99 % (z = 2.33) costaría
    # bastante más inventario inmovilizado por poca ganancia en este contexto.
    REPOSICION_NIVEL_SERVICIO = Decimal("0.95")
    REPOSICION_Z = Decimal("1.65")
    # Horizonte de compra T: la cantidad sugerida cubre la demora más 30 días,
    # es decir, aproximadamente una compra por mes (ciclo de compra habitual
    # de una pyme y compatible con el horizonte de 60 días de historia).
    REPOSICION_HORIZONTE_DIAS = 30

    # ----- Explicación redactada por un modelo de lenguaje (OPCIONAL) -----
    # El modelo solo redacta el texto; las cifras las calcula reposicion.py.
    # Sin clave, el sistema usa una plantilla y funciona igual.
    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
    # Haiku 5.5: rápido y barato, de sobra para 2 o 3 oraciones. Se cambia desde
    # el .env sin tocar código.
    MODELO_IA = os.getenv("MODELO_IA", "claude-haiku-5-5")
    # Timeout corto: la explicación es un adorno; si la API tarda, se usa la
    # plantilla en lugar de hacer esperar a quien está mirando la pantalla.
    TIMEOUT_IA_SEGUNDOS = float(os.getenv("TIMEOUT_IA_SEGUNDOS", "15"))
    # Solo para pruebas: un cliente falso que reemplaza al real.
    CLIENTE_IA = None

    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL",
        "mysql+pymysql://root@localhost:3306/erp_grupo21_flask",
    )
    SECRET_KEY = os.getenv("SECRET_KEY", "clave-insegura-solo-para-desarrollo")

    # Reconecta si MariaDB cortó una conexión ociosa, en vez de fallar la request.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # ----- Caducidad de sesión -----
    # Una sesión abandonada es una puerta abierta: si alguien deja el sistema
    # abierto en una máquina compartida del depósito, a los 30 minutos sin
    # actividad deja de servir.
    PERMANENT_SESSION_LIFETIME = timedelta(
        minutes=int(os.getenv("MINUTOS_SESION", "30"))
    )
    # El plazo se renueva con cada pedido: cuenta la inactividad, no el tiempo
    # total conectado. Trabajar ocho horas seguidas no obliga a reloguearse.
    SESSION_REFRESH_EACH_REQUEST = True

    # ----- Protección de la cookie de sesión -----
    # JavaScript no puede leerla: aunque se cuele un script en una página,
    # no puede robar la sesión.
    SESSION_COOKIE_HTTPONLY = True
    # No se envía cuando el pedido viene de otro sitio: frena los ataques CSRF
    # más simples (un formulario escondido en otra página).
    SESSION_COOKIE_SAMESITE = "Lax"
    # Solo por HTTPS. En desarrollo va en False porque se usa http://localhost.
    SESSION_COOKIE_SECURE = os.getenv("COOKIE_SEGURA", "false").lower() == "true"
