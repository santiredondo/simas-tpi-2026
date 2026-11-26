"""Registro de compras.

    Listado      GET       /compras
    Nueva        GET/POST  /compras/nueva          (elige proveedor, crea borrador)
    Detalle      GET       /compras/<id>           (arma el borrador)
    Renglones    POST      /compras/<id>/lineas    y  /lineas/<linea_id>/quitar
    Confirmar    POST      /compras/<id>/confirmar (suma stock y actualiza costo)
    Anular       POST      /compras/<id>/anular    (resta stock)

Solo COMPRADOR y ADMINISTRADOR.
"""

from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import select

from erp.extensiones import db
from erp.modelos import Compra, MovimientoStock, Producto, Proveedor
from erp.seguridad import rol_requerido
from erp.servicios import (
    ErrorDeNegocio,
    agregar_linea_compra,
    anular_compra,
    confirmar_compra,
    quitar_linea_compra,
)

bp = Blueprint("compras", __name__, url_prefix="/compras")


@bp.before_request
@rol_requerido("COMPRADOR", "ADMINISTRADOR")
def solo_compradores():
    """Se aplica a TODAS las rutas del blueprint, incluidas las futuras.

    Esconder el link en el menú no es seguridad: la URL se puede escribir a mano.
    """
    return None


def _buscar_compra(id_compra: int) -> Compra:
    return db.get_or_404(Compra, id_compra, description="Compra inexistente")


def _decimal(texto: str | None) -> Decimal:
    """Convierte el texto del formulario (admite coma decimal) o lanza InvalidOperation."""
    return Decimal((texto or "").strip().replace(",", "."))


# ---------------------------------------------------------------------------
# Listado
# ---------------------------------------------------------------------------
@bp.get("/")
def listar():
    estado = request.args.get("estado", "")

    consulta = select(Compra)
    if estado:
        consulta = consulta.where(Compra.estado == estado)

    compras = db.session.scalars(consulta.order_by(Compra.fecha.desc(), Compra.id.desc())).all()

    return render_template("compras/lista.html", compras=compras, estado=estado)


# ---------------------------------------------------------------------------
# Nueva compra: elegir proveedor y abrir el borrador
# ---------------------------------------------------------------------------
@bp.route("/nueva", methods=["GET", "POST"])
def nueva():
    proveedores = db.session.scalars(
        select(Proveedor).where(Proveedor.activo.is_(True)).order_by(Proveedor.razon_social)
    ).all()

    if request.method == "GET":
        # Si se acaba de cargar un proveedor desde esta misma pantalla, vuelve
        # con su id para dejarlo elegido.
        preseleccionado = request.args.get("proveedor", type=int)
        return render_template(
            "compras/nueva.html",
            proveedores=proveedores,
            errores={},
            preseleccionado=preseleccionado,
        )

    proveedor_id = request.form.get("proveedor_id")
    if not proveedor_id or not proveedor_id.isdigit():
        return (
            render_template(
                "compras/nueva.html",
                proveedores=proveedores,
                errores={"proveedor_id": "Elegí un proveedor"},
                preseleccionado=None,
            ),
            400,
        )

    proveedor = db.session.get(Proveedor, int(proveedor_id))
    if proveedor is None or not proveedor.activo:
        return (
            render_template(
                "compras/nueva.html",
                proveedores=proveedores,
                errores={"proveedor_id": "El proveedor no está disponible"},
                preseleccionado=None,
            ),
            400,
        )

    compra = Compra(
        proveedor_id=proveedor.id,
        observaciones=(request.form.get("observaciones") or "").strip() or None,
    )
    db.session.add(compra)
    db.session.commit()

    flash(f"Compra #{compra.id} abierta. Agregá los productos.", "exito")
    return redirect(url_for("compras.detalle", id_compra=compra.id))


# ---------------------------------------------------------------------------
# Detalle / armado del borrador
# ---------------------------------------------------------------------------
@bp.get("/<int:id_compra>")
def detalle(id_compra: int):
    compra = _buscar_compra(id_compra)

    # A diferencia de la venta, se ofrecen todos los productos activos, también
    # los de stock 0: justamente esos son los que hay que reponer.
    productos = db.session.scalars(
        select(Producto).where(Producto.activo.is_(True)).order_by(Producto.codigo)
    ).all()

    movimientos = db.session.scalars(
        select(MovimientoStock)
        .where(MovimientoStock.compra_id == compra.id)
        .order_by(MovimientoStock.id)
    ).all()

    return render_template(
        "compras/detalle.html",
        compra=compra,
        productos=productos,
        movimientos=movimientos,
    )


@bp.post("/<int:id_compra>/lineas")
def agregar(id_compra: int):
    compra = _buscar_compra(id_compra)

    try:
        cantidad = _decimal(request.form.get("cantidad"))
        costo_unitario = _decimal(request.form.get("costo_unitario"))
        producto_id = int(request.form.get("producto_id", 0))
    except (InvalidOperation, ValueError):
        flash("Elegí un producto y cargá cantidad y costo como números.", "error")
        return redirect(url_for("compras.detalle", id_compra=compra.id))

    try:
        agregar_linea_compra(compra, producto_id, cantidad, costo_unitario)
        flash("Producto agregado.", "exito")
    except ErrorDeNegocio as error:
        flash(str(error), "error")

    return redirect(url_for("compras.detalle", id_compra=compra.id))


@bp.post("/<int:id_compra>/lineas/<int:id_linea>/quitar")
def quitar(id_compra: int, id_linea: int):
    compra = _buscar_compra(id_compra)

    try:
        quitar_linea_compra(compra, id_linea)
        flash("Renglón quitado.", "exito")
    except ErrorDeNegocio as error:
        flash(str(error), "error")

    return redirect(url_for("compras.detalle", id_compra=compra.id))


# ---------------------------------------------------------------------------
# Confirmar y anular
# ---------------------------------------------------------------------------
@bp.post("/<int:id_compra>/confirmar")
def confirmar(id_compra: int):
    compra = _buscar_compra(id_compra)

    try:
        confirmar_compra(compra)
        flash(f"Compra #{compra.id} confirmada. El stock fue repuesto.", "exito")
    except ErrorDeNegocio as error:
        flash(str(error), "error")

    return redirect(url_for("compras.detalle", id_compra=compra.id))


@bp.route("/<int:id_compra>/anular", methods=["GET", "POST"])
def anular(id_compra: int):
    compra = _buscar_compra(id_compra)

    if request.method == "GET":
        return render_template("compras/anular.html", compra=compra)

    try:
        anular_compra(compra)
        flash(f"Compra #{compra.id} anulada. El stock fue restado.", "exito")
    except ErrorDeNegocio as error:
        flash(str(error), "error")

    return redirect(url_for("compras.detalle", id_compra=compra.id))
