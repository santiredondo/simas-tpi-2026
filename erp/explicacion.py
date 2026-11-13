"""Explicación en castellano de una sugerencia de reposición.

Rol EXACTO del modelo de lenguaje en este sistema: redactar. Recibe cifras que
ya calculó reposicion.py y las convierte en 2 o 3 oraciones. Nunca calcula,
corrige ni agrega números. Para que eso sea una garantía y no una promesa:

  1. Solo se le manda el diccionario de cifras ya calculadas.
  2. Se le pide explícitamente que no introduzca ninguna cifra nueva.
  3. El texto que devuelve se REVISA: si menciona un número que no está entre
     los enviados, se descarta y se usa la plantilla.
  4. Cualquier falla (sin clave, timeout, error de la API, texto vacío) cae a la
     plantilla. El error va al log del servidor, nunca a la pantalla.

Sin ANTHROPIC_API_KEY el sistema funciona exactamente igual, con la plantilla.
"""

import json
import logging
import re
from decimal import Decimal, InvalidOperation

log = logging.getLogger("erp.reposicion")

LARGO_MAXIMO = 900

SISTEMA = (
    "Sos un asistente de un ERP de manufactura. Redactás en castellano rioplatense, "
    "en 2 o 3 oraciones, una explicación clara para quien compra de por qué se "
    "sugiere reponer un producto. Te paso las cifras ya calculadas por el sistema. "
    "REGLAS: usá únicamente esas cifras, tal como vienen; no calcules, no redondees, "
    "no estimes ni agregues ningún número que no esté en los datos. No des órdenes: "
    "es una sugerencia que la persona decide. Respondé solo con el texto, sin títulos "
    "ni listas."
)


_PLURALES = {"UNIDAD": "unidades", "KG": "kg", "LITRO": "litros", "METRO": "metros", "CAJA": "cajas"}


def _fmt(valor: Decimal) -> str:
    """5.00 -> '5' · 4.95 -> '4,95' (sin ceros de relleno, coma decimal)."""
    texto = f"{Decimal(valor):.2f}"
    if "." in texto:
        texto = texto.rstrip("0").rstrip(".")
    return texto.replace(".", ",")


def armar_cifras(sugerencia) -> dict:
    """Cifras de una sugerencia, en texto, listas para la plantilla y para el modelo."""
    producto = sugerencia.producto
    return {
        "producto": f"{producto.codigo} — {producto.nombre}",
        # Plural: las cantidades casi nunca son 1 ("27 unidades", no "27 unidad").
        "unidad": _PLURALES.get(producto.unidad, producto.unidad.lower()),
        "stock_actual": _fmt(sugerencia.stock_al_calcular),
        "demanda_diaria_promedio": _fmt(sugerencia.demanda_diaria),
        "desvio_diario": _fmt(sugerencia.desvio_diario),
        "demora_proveedor_dias": str(sugerencia.demora_dias),
        "nivel_servicio_porcentaje": _fmt(sugerencia.nivel_servicio * 100),
        "stock_seguridad": _fmt(sugerencia.stock_seguridad),
        "punto_reposicion": _fmt(sugerencia.punto_reposicion),
        "cantidad_sugerida": _fmt(sugerencia.cantidad_sugerida),
        "dias_hasta_quiebre": _fmt(sugerencia.dias_hasta_quiebre),
        "dias_a_cubrir": str(sugerencia.demora_dias + sugerencia.horizonte_dias),
        "dias_analizados": str(sugerencia.dias_analizados),
    }


# ---------------------------------------------------------------------------
# Plantilla (siempre disponible)
# ---------------------------------------------------------------------------
def plantilla(c: dict) -> str:
    return (
        f"{c['producto']}: quedan {c['stock_actual']} {c['unidad']} y se venden en promedio "
        f"{c['demanda_diaria_promedio']} por día, así que alcanzan para unos "
        f"{c['dias_hasta_quiebre']} días. El proveedor demora {c['demora_proveedor_dias']} días "
        f"y conviene reponer cuando el stock baja de {c['punto_reposicion']} "
        f"(incluye {c['stock_seguridad']} de stock de seguridad para un nivel de servicio "
        f"del {c['nivel_servicio_porcentaje']} %). Se sugiere comprar "
        f"{c['cantidad_sugerida']} {c['unidad']} para cubrir {c['dias_a_cubrir']} días."
    )


# ---------------------------------------------------------------------------
# Modelo de lenguaje (opcional)
# ---------------------------------------------------------------------------
_NUMERO = re.compile(r"\d+(?:[.,]\d+)?")


def _numeros(texto: str) -> set[Decimal]:
    encontrados = set()
    for crudo in _NUMERO.findall(texto):
        try:
            encontrados.add(Decimal(crudo.replace(",", ".")))
        except InvalidOperation:
            continue
    return encontrados


def verificar_sin_cifras_nuevas(texto: str, cifras: dict) -> None:
    """Lanza ValueError si el texto menciona un número que no vino en las cifras.

    Se aceptan las cifras tal cual y su redondeo a 0 o 1 decimal ("4,95" puede
    aparecer como "5"), pero ningún valor distinto.
    """
    permitidos = set()
    for valor in _numeros(" ".join(cifras.values())):
        permitidos.add(valor)
        permitidos.add(valor.quantize(Decimal("1")))
        permitidos.add(valor.quantize(Decimal("0.1")))

    for numero in _numeros(texto):
        if numero not in permitidos:
            raise ValueError(f"el texto menciona una cifra que no se envió: {numero}")


def _cliente_real(api_key: str, timeout: float):
    """Cliente real de Anthropic. Se importa acá para que el sistema arranque
    aunque el paquete no esté instalado. Las pruebas reemplazan esta función."""
    import anthropic

    # max_retries=0: con timeout corto, reintentar solo alargaría la espera.
    return anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=0)


def _obtener_cliente(config):
    inyectado = config.get("CLIENTE_IA")
    if inyectado is not None:
        return inyectado

    clave = (config.get("ANTHROPIC_API_KEY") or "").strip()
    if not clave:
        return None

    try:
        return _cliente_real(clave, config.get("TIMEOUT_IA_SEGUNDOS", 15))
    except Exception as error:  # paquete ausente, configuración inválida...
        log.warning("No se pudo crear el cliente de IA (%s): %s", type(error).__name__, error)
        return None


def _redactar(cliente, modelo: str, cifras: dict) -> str:
    respuesta = cliente.messages.create(
        model=modelo,
        max_tokens=1500,
        system=SISTEMA,
        # effort bajo: es parafrasear unas cifras, no resolver un problema.
        output_config={"effort": "low"},
        messages=[
            {
                "role": "user",
                "content": "Cifras calculadas por el sistema:\n"
                + json.dumps(cifras, ensure_ascii=False, indent=2),
            }
        ],
    )
    texto = "".join(
        bloque.text for bloque in respuesta.content if getattr(bloque, "type", None) == "text"
    ).strip()

    if not texto:
        raise ValueError("el modelo devolvió un texto vacío")
    if len(texto) > LARGO_MAXIMO:
        raise ValueError("el modelo devolvió un texto demasiado largo")
    return texto


def explicar(sugerencia, config) -> tuple[str, str]:
    """Devuelve (texto, origen) con origen 'LLM' o 'PLANTILLA'. Nunca lanza."""
    cifras = armar_cifras(sugerencia)

    cliente = _obtener_cliente(config)
    if cliente is None:
        return plantilla(cifras), "PLANTILLA"

    try:
        texto = _redactar(cliente, config.get("MODELO_IA", ""), cifras)
        verificar_sin_cifras_nuevas(texto, cifras)
        return texto, "LLM"
    except Exception as error:
        # Al log, no a la pantalla: quien compra no tiene nada que hacer con esto.
        log.warning(
            "Explicación por IA descartada, se usa la plantilla (%s): %s",
            type(error).__name__,
            error,
        )
        return plantilla(cifras), "PLANTILLA"
