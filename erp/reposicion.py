"""Cálculo de la sugerencia de reposición: funciones PURAS.

No importan Flask, SQLAlchemy ni nada de la base: reciben números y devuelven
números. Eso las hace testeables sin servidor y, sobre todo, AUDITABLES: dada la
misma serie de demanda, el mismo stock y los mismos parámetros, el resultado es
siempre el mismo. Los números de una sugerencia nunca los produce un modelo de
lenguaje (ver erp/explicacion.py): salen de acá.

Modelo (punto de reposición con stock de seguridad, demanda normal):

    d̄   = media de la demanda diaria                      (últimos N días)
    σ   = desvío muestral (n-1) de la demanda diaria
    SS  = z · σ · √L            stock de seguridad
    ROP = d̄ · L + SS            punto de reposición
    Q   = ceil(d̄ · (L + T) + SS − stock), mínimo 0
    días_hasta_quiebre = stock / d̄

    L = demora del proveedor (días) · T = horizonte de compra (días)
    z = 1.65 para un nivel de servicio del 95 %

Hay sugerencia solo si stock <= ROP. Todo en Decimal, nunca float.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

CENTAVOS = Decimal("0.01")

METODO = "Punto de reposicion con stock de seguridad (demanda normal)"


@dataclass(frozen=True)
class Calculo:
    """Resultado del cálculo. Si `suficiente` es False, solo `motivo` es válido."""

    suficiente: bool
    hay_sugerencia: bool = False
    motivo: str | None = None
    dias_analizados: int = 0
    demanda_diaria: Decimal | None = None       # d̄
    desvio_diario: Decimal | None = None        # σ
    stock_seguridad: Decimal | None = None      # SS
    punto_reposicion: Decimal | None = None     # ROP
    cantidad_sugerida: Decimal | None = None    # Q
    dias_hasta_quiebre: Decimal | None = None


def _a_centavos(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVOS, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Serie de demanda
# ---------------------------------------------------------------------------
def construir_serie(
    ventas_por_dia: dict[date, Decimal], hoy: date, n_dias: int
) -> list[Decimal]:
    """Arma la serie de demanda diaria de los últimos `n_dias` días COMPLETOS.

    - La ventana es [hoy - n_dias, hoy - 1]: el día de hoy no se cuenta porque
      está a medias y subestimaría la demanda.
    - Los días sin venta valen 0 (no son "datos faltantes": son demanda cero).
    - La serie arranca en la PRIMERA venta de la ventana, no en el borde: si un
      producto empezó a venderse hace 20 días, los 40 días anteriores no son
      "demanda cero", son tiempo en que el producto no existía comercialmente.
    - Sin ventas en la ventana, devuelve lista vacía.
    """
    desde = hoy - timedelta(days=n_dias)
    hasta = hoy - timedelta(days=1)

    en_ventana = {d: q for d, q in ventas_por_dia.items() if desde <= d <= hasta}
    if not en_ventana:
        return []

    inicio = min(en_ventana)
    cantidad_de_dias = (hasta - inicio).days + 1
    return [
        en_ventana.get(inicio + timedelta(days=i), Decimal("0"))
        for i in range(cantidad_de_dias)
    ]


def media(serie: list[Decimal]) -> Decimal:
    return sum(serie, Decimal("0")) / Decimal(len(serie))


def desvio_muestral(serie: list[Decimal]) -> Decimal:
    """Desvío estándar muestral (divide por n-1). Con un solo dato vale 0."""
    n = len(serie)
    if n < 2:
        return Decimal("0")
    d_media = media(serie)
    suma_cuadrados = sum(((x - d_media) ** 2 for x in serie), Decimal("0"))
    return (suma_cuadrados / Decimal(n - 1)).sqrt()


# ---------------------------------------------------------------------------
# Cálculo
# ---------------------------------------------------------------------------
def calcular(
    serie: list[Decimal],
    stock: Decimal,
    demora_dias: int,
    z: Decimal,
    horizonte_dias: int,
    min_dias_historia: int,
) -> Calculo:
    """Calcula d̄, σ, SS, ROP, Q y días hasta el quiebre a partir de la serie."""
    dias = len(serie)

    if dias == 0 or sum(serie, Decimal("0")) == 0:
        return Calculo(
            suficiente=False,
            dias_analizados=dias,
            motivo="Datos insuficientes: no hay ventas en el período analizado.",
        )
    if dias < min_dias_historia:
        return Calculo(
            suficiente=False,
            dias_analizados=dias,
            motivo=(
                f"Datos insuficientes: hay solo {dias} días con historia y "
                f"se necesitan al menos {min_dias_historia}."
            ),
        )

    demanda = media(serie)
    desvio = desvio_muestral(serie)
    demora = Decimal(demora_dias)
    horizonte = Decimal(horizonte_dias)

    # Los intermedios se mantienen SIN redondear: así cada cifra publicada es el
    # redondeo de la fórmula exacta y no el redondeo de un redondeo.
    stock_seguridad = z * desvio * demora.sqrt()
    punto_reposicion = demanda * demora + stock_seguridad
    cantidad = demanda * (demora + horizonte) + stock_seguridad - stock
    cantidad = max(Decimal("0"), cantidad.to_integral_value(rounding=ROUND_CEILING))
    dias_hasta_quiebre = stock / demanda

    return Calculo(
        suficiente=True,
        hay_sugerencia=stock <= punto_reposicion,
        dias_analizados=dias,
        demanda_diaria=_a_centavos(demanda),
        desvio_diario=_a_centavos(desvio),
        stock_seguridad=_a_centavos(stock_seguridad),
        punto_reposicion=_a_centavos(punto_reposicion),
        cantidad_sugerida=_a_centavos(cantidad),
        dias_hasta_quiebre=_a_centavos(dias_hasta_quiebre),
    )
