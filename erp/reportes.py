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
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from erp.extensiones import db
from erp.modelos import Producto, Venta, a_hora_local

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
