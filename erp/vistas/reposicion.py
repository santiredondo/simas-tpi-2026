"""Sugerencias de reposición.

    Listado      GET   /reposicion
    Recalcular   POST  /reposicion/recalcular        (genera sugerencias nuevas)
    Aceptar      GET/POST  /reposicion/<id>/aceptar  (pide proveedor, crea compra BORRADOR)
    Rechazar     POST  /reposicion/<id>/rechazar

La IA sugiere, la persona confirma: ninguna de estas rutas toca el stock ni
confirma una compra. Aceptar deja un BORRADOR que se revisa y confirma en Compras.

Solo COMPRADOR y ADMINISTRADOR (mismo mecanismo que Compras).
"""

from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from sqlalchemy import select

from erp.extensiones import db
from erp.modelos import Proveedor, SugerenciaReposicion
from erp.seguridad import rol_requerido
from erp.servicio_reposicion import (
    aceptar_sugerencia,
    recalcular,
    rechazar_sugerencia,
    ultimas_sugerencias,
)
from erp.servicios import ErrorDeNegocio

bp = Blueprint("reposicion", __name__, url_prefix="/reposicion")


@bp.before_request
@rol_requerido("COMPRADOR", "ADMINISTRADOR")
def solo_compradores():
    """Se aplica a TODAS las rutas del blueprint, incluidas las futuras."""
    return None


def _buscar(id_sugerencia: int) -> SugerenciaReposicion:
    return db.get_or_404(SugerenciaReposicion, id_sugerencia, description="Sugerencia inexistente")


@bp.get("/")
def listar():
    return render_template("reposicion/lista.html", sugerencias=ultimas_sugerencias())


@bp.post("/recalcular")
def recalcular_ahora():
    resumen = recalcular()
    nuevas = len(resumen.sugerencias)
    if nuevas:
        flash(
            f"Se generaron {nuevas} sugerencia{'' if nuevas == 1 else 's'} nueva"
            f"{'' if nuevas == 1 else 's'}. Revisalas: nada se compra hasta que vos lo aceptes.",
            "exito",
        )
    else:
        flash("Recalculado: ningún producto necesita reposición por ahora.", "exito")
    if resumen.sin_sugerencia:
        flash(
            f"{len(resumen.sin_sugerencia)} producto(s) sin sugerencia (stock suficiente "
            "o datos insuficientes).",
            "info",
        )
    return redirect(url_for("reposicion.listar"))


@bp.route("/<int:id_sugerencia>/aceptar", methods=["GET", "POST"])
def aceptar(id_sugerencia: int):
    sugerencia = _buscar(id_sugerencia)

    if sugerencia.aceptada is not None:
        flash("Esa sugerencia ya fue resuelta.", "error")
        return redirect(url_for("reposicion.listar"))

    proveedores = db.session.scalars(
        select(Proveedor).where(Proveedor.activo.is_(True)).order_by(Proveedor.razon_social)
    ).all()
    errores: dict[str, str] = {}

    if request.method == "POST":
        proveedor_id = request.form.get("proveedor_id", "")
        if not proveedor_id.isdigit():
            errores["proveedor_id"] = "Elegí un proveedor."

        costo = None
        texto_costo = (request.form.get("costo") or "").strip()
        if texto_costo:
            try:
                costo = Decimal(texto_costo.replace(",", "."))
                if costo <= 0:
                    raise InvalidOperation
            except InvalidOperation:
                errores["costo"] = "El costo tiene que ser un número mayor que cero."

        if not errores:
            try:
                compra = aceptar_sugerencia(
                    sugerencia.id, g.usuario.id, int(proveedor_id), costo
                )
            except ErrorDeNegocio as error:
                flash(str(error), "error")
                return redirect(url_for("reposicion.listar"))
            flash(
                f"Compra #{compra.id} creada en BORRADOR con la cantidad sugerida. "
                "Revisala y confirmala cuando corresponda: todavía no cambió el stock.",
                "exito",
            )
            return redirect(url_for("compras.detalle", id_compra=compra.id))

    return render_template(
        "reposicion/aceptar.html",
        sugerencia=sugerencia,
        proveedores=proveedores,
        errores=errores,
    )


@bp.post("/<int:id_sugerencia>/rechazar")
def rechazar(id_sugerencia: int):
    sugerencia = _buscar(id_sugerencia)
    try:
        rechazar_sugerencia(sugerencia.id, g.usuario.id)
    except ErrorDeNegocio as error:
        flash(str(error), "error")
    else:
        flash(f"Sugerencia #{sugerencia.id} rechazada.", "exito")
    return redirect(url_for("reposicion.listar"))
