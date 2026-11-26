"""Reportes: consultas de solo lectura. No modifican nada.

- ventas_por_mes: solo ventas CONFIRMADAS (una anulada nunca se concretó).
  El mes se asigna DESPUÉS de convertir a hora argentina: una venta del 31 a las
  22:00 locales está guardada en UTC como 1.° del mes siguiente, y contarla ahí
  movería plata de un mes a otro.
- valor_stock: stock × costo de los productos activos. Los que todavía no tienen
  costo (nunca se compraron) no se pueden valuar y se informan aparte, en vez de
  valuarlos en cero y subestimar el inventario sin avisar.
"""

from dataclasses import dataclass, field
import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from erp.extensiones import db
from erp.modelos import Producto, Venta, a_hora_local, ahora

CENTAVOS = Decimal("0.01")


@dataclass
class MesVentas:
    mes: str  # "2026-11"
    cantidad: int = 0
    total: Decimal = Decimal("0.00")


def _meses_entre(desde: date, hasta: date) -> list[str]:
    meses = []
    anio, mes = desde.year, desde.month
    while (anio, mes) <= (hasta.year, hasta.month):
        meses.append(f"{anio:04d}-{mes:02d}")
        mes += 1
        if mes == 13:
            anio, mes = anio + 1, 1
    return meses


def ventas_por_mes(desde: date, hasta: date) -> list[MesVentas]:
    """Ventas confirmadas por mes (hora local) entre dos fechas locales inclusive.

    Devuelve todos los meses del rango, también los que no tuvieron ventas.
    """
    resultado = {mes: MesVentas(mes) for mes in _meses_entre(desde, hasta)}

    # Margen de un día a cada lado en UTC; el corte exacto se hace en hora local.
    ini = datetime.combine(desde - timedelta(days=1), datetime.min.time())
    fin = datetime.combine(hasta + timedelta(days=2), datetime.min.time())
    ventas = db.session.scalars(
        select(Venta).where(
            Venta.estado == "CONFIRMADA", Venta.fecha >= ini, Venta.fecha < fin
        )
    ).all()

    for venta in ventas:
        dia_local = date.fromisoformat(a_hora_local(venta.fecha, "%Y-%m-%d"))
        if not (desde <= dia_local <= hasta):
            continue
        fila = resultado[f"{dia_local.year:04d}-{dia_local.month:02d}"]
        fila.cantidad += 1
        fila.total += venta.total

    return list(resultado.values())


@dataclass
class ValorStock:
    valuados: list = field(default_factory=list)  # (producto, valor)
    sin_costo: list = field(default_factory=list)  # productos
    total: Decimal = Decimal("0.00")


def valor_stock() -> ValorStock:
    """Valor del inventario activo a costo (promedio ponderado)."""
    resultado = ValorStock()
    productos = db.session.scalars(
        select(Producto).where(Producto.activo.is_(True)).order_by(Producto.codigo)
    ).all()

    for producto in productos:
        if producto.costo is None:
            resultado.sin_costo.append(producto)
            continue
        valor = (producto.stock * producto.costo).quantize(CENTAVOS)
        resultado.valuados.append((producto, valor))
        resultado.total += valor

    return resultado


def metricas_productos() -> dict:
    """Las tres métricas de arriba del listado de productos."""
    productos = db.session.scalars(
        select(Producto).where(Producto.activo.is_(True))
    ).all()
    return {
        "activos": len(productos),
        # Mismo criterio que la consulta de verificación del script SQL.
        "a_reponer": sum(1 for p in productos if p.stock <= p.stock_minimo),
        "valor_inventario": valor_stock().total,
    }


# ---------------------------------------------------------------------------
# Tablero de inicio
# ---------------------------------------------------------------------------
def hoy_local() -> date:
    """Fecha de hoy en Argentina."""
    return date.fromisoformat(a_hora_local(ahora(), "%Y-%m-%d"))


def rango_ultimos_meses(hoy: date, cantidad: int = 6) -> tuple[date, date]:
    """(desde, hasta): el mes actual y los `cantidad - 1` anteriores, hasta hoy."""
    indice = hoy.year * 12 + (hoy.month - 1) - (cantidad - 1)
    return date(indice // 12, indice % 12 + 1, 1), hoy


@dataclass
class VentasVsAnterior:
    actual: Decimal
    anterior: Decimal
    variacion: Decimal | None  # en %, None si el mes anterior fue 0
    tramo_actual: tuple[date, date]
    tramo_anterior: tuple[date, date]


def ventas_mes_vs_anterior(hoy: date) -> VentasVsAnterior:
    """Ventas del mes en curso (del 1 a hoy) contra el MISMO TRAMO del mes anterior.

    Comparar el mes parcial con el mes anterior completo daría siempre una caída
    falsa a principios de mes: se compara del 1 al día N en ambos. Si el mes
    anterior tiene menos días que N (hoy es 31 y el anterior tuvo 30), el tramo
    anterior se corta en su último día.
    """
    inicio_actual = hoy.replace(day=1)
    ultimo_anterior = inicio_actual - timedelta(days=1)
    inicio_anterior = ultimo_anterior.replace(day=1)
    dia_tope = min(hoy.day, calendar.monthrange(ultimo_anterior.year, ultimo_anterior.month)[1])
    fin_anterior = inicio_anterior.replace(day=dia_tope)

    # ventas_por_mes ya cuenta solo CONFIRMADAS y asigna el mes en hora local.
    actual = ventas_por_mes(inicio_actual, hoy)[0].total
    anterior = ventas_por_mes(inicio_anterior, fin_anterior)[0].total

    variacion = None
    if anterior > 0:
        variacion = ((actual - anterior) / anterior * 100).quantize(Decimal("0.1"))

    return VentasVsAnterior(
        actual, anterior, variacion, (inicio_actual, hoy), (inicio_anterior, fin_anterior)
    )


def sugerencias_pendientes() -> list:
    """Última sugerencia de cada producto activo que nadie resolvió todavía.

    Ordenadas por días hasta el quiebre (la más urgente primero).
    """
    # Import local: servicio_reposicion importa servicios y explicacion, que
    # no hacen falta para el resto de los reportes.
    from erp.servicio_reposicion import ultimas_sugerencias

    return [s for s in ultimas_sugerencias() if s.aceptada is None]


def tablero(rol: str, hoy: date | None = None) -> dict:
    """Datos del tablero de inicio, SOLO los que le corresponden al rol.

    Lo que el rol no puede ver ni se calcula: el control está acá, en el
    servidor, y no en la plantilla.
        VENDEDOR       ventas
        COMPRADOR      stock y reposición
        ADMINISTRADOR  todo
    """
    hoy = hoy or hoy_local()
    datos: dict = {"hoy": hoy}

    if rol in ("ADMINISTRADOR", "VENDEDOR"):
        datos["ventas"] = ventas_mes_vs_anterior(hoy)
        desde, hasta = rango_ultimos_meses(hoy)
        datos["meses"] = ventas_por_mes(desde, hasta)

    if rol in ("ADMINISTRADOR", "COMPRADOR"):
        metricas = metricas_productos()
        datos["valor_inventario"] = metricas["valor_inventario"]
        datos["a_reponer"] = metricas["a_reponer"]
        pendientes = sugerencias_pendientes()
        datos["pendientes"] = len(pendientes)
        datos["urgentes"] = pendientes[:5]

    return datos


# ---------------------------------------------------------------------------
# Rótulos del gráfico de ventas por mes
# ---------------------------------------------------------------------------
def primera_venta_local() -> date | None:
    """Día local de la primera venta confirmada (None si no hay ninguna)."""
    primera = db.session.scalar(
        select(func.min(Venta.fecha)).where(Venta.estado == "CONFIRMADA")
    )
    return date.fromisoformat(a_hora_local(primera, "%Y-%m-%d")) if primera else None


def aclaracion_mes(mes: str, hoy: date, primera: date | None, primer_mes: str) -> str:
    """Aclaración de un mes cuyos datos no cubren todos sus días, o "" si está completo.

    - mes en curso: "al 26" (solo corre hasta hoy);
    - primer mes del gráfico con historial incompleto al principio: "desde el 28"
      (la primera venta no fue el día 1);
    - si ocurren las dos cosas a la vez: "del 5 al 26".
    """
    en_curso = mes == f"{hoy.year:04d}-{hoy.month:02d}"
    desde = (
        primera is not None
        and mes == primer_mes
        and mes == f"{primera.year:04d}-{primera.month:02d}"
        and primera.day > 1
    )
    if en_curso and desde:
        return f"del {primera.day} al {hoy.day}"
    if en_curso:
        return f"al {hoy.day}"
    if desde:
        return f"desde el {primera.day}"
    return ""
