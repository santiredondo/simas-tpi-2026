"""Reportes (solo lectura).

    Ventas por mes   GET  /reportes/ventas     ADMINISTRADOR y VENDEDOR
    Valor del stock  GET  /reportes/stock      ADMINISTRADOR y COMPRADOR

Los permisos son por ruta (no por blueprint) porque cada reporte tiene su propio
conjunto de roles. Se validan en el servidor, igual que en Compras.
"""

from datetime import date, datetime

from flask import Blueprint, flash, render_template, request

from erp.modelos import a_hora_local, ahora
from erp.reportes import valor_stock, ventas_por_mes
from erp.seguridad import rol_requerido

bp = Blueprint("reportes", __name__, url_prefix="/reportes")


def _fecha(texto: str | None) -> date | None:
    try:
        return datetime.strptime((texto or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


@bp.get("/ventas")
@rol_requerido("ADMINISTRADOR", "VENDEDOR")
def ventas():
    hoy = date.fromisoformat(a_hora_local(ahora(), "%Y-%m-%d"))

    # Por defecto, los últimos 6 meses (mes actual y los 5 anteriores).
    mes_inicio = hoy.month - 5
    anio_inicio = hoy.year + (mes_inicio - 1) // 12
    mes_inicio = (mes_inicio - 1) % 12 + 1
    desde = _fecha(request.args.get("desde")) or date(anio_inicio, mes_inicio, 1)
    hasta = _fecha(request.args.get("hasta")) or hoy

    if desde > hasta:
        flash("La fecha «desde» no puede ser posterior a «hasta».", "error")
        desde, hasta = hasta, desde

    meses = ventas_por_mes(desde, hasta)
    return render_template(
        "reportes/ventas.html",
        meses=meses,
        desde=desde,
        hasta=hasta,
        maximo=max((m.total for m in meses), default=0),
        total=sum((m.total for m in meses), 0),
        cantidad=sum(m.cantidad for m in meses),
    )


@bp.get("/stock")
@rol_requerido("ADMINISTRADOR", "COMPRADOR")
def stock():
    return render_template("reportes/stock.html", datos=valor_stock())
