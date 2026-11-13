"""CRUD de Proveedores.

Espejo de clientes:
    Create -> GET/POST  /proveedores/nuevo
    Read   -> GET       /proveedores            (listado con búsqueda)
    Update -> GET/POST  /proveedores/<id>/editar
    Delete -> GET/POST  /proveedores/<id>/baja  (baja lógica)

Solo COMPRADOR y ADMINISTRADOR: ver a quién se le compra y a qué costo no es
asunto de ventas.
"""

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import or_, select

from erp.extensiones import db
from erp.modelos import Proveedor
from erp.seguridad import rol_requerido
from erp.validaciones import validar_proveedor

bp = Blueprint("proveedores", __name__, url_prefix="/proveedores")


@bp.before_request
@rol_requerido("COMPRADOR", "ADMINISTRADOR")
def solo_compradores():
    """Se aplica a TODAS las rutas del blueprint, incluidas las futuras.

    Esconder el link en el menú no es seguridad: la URL se puede escribir a mano.
    """
    return None


def _buscar_proveedor(id_proveedor: int) -> Proveedor:
    return db.get_or_404(Proveedor, id_proveedor, description="Proveedor inexistente")


def _destino_de_vuelta() -> str | None:
    """Ruta a la que volver después del alta, si vino de otra pantalla.

    Solo se acepta una ruta interna: un destino con http:// externo convertiría
    el formulario en un trampolín hacia otro sitio.
    """
    destino = request.args.get("volver") or request.form.get("volver") or ""
    if destino.startswith("/") and not destino.startswith("//"):
        return destino
    return None


def _cuit_repetido(cuit: str | None, excluir_id: int | None = None) -> bool:
    """True si otro proveedor ya tiene ese CUIT.

    Un CUIT vacío nunca choca: puede haber muchos proveedores sin CUIT.
    """
    if not cuit:
        return False

    consulta = select(Proveedor).where(Proveedor.cuit == cuit)
    if excluir_id is not None:
        consulta = consulta.where(Proveedor.id != excluir_id)
    return db.session.scalar(consulta) is not None


# ---------------------------------------------------------------------------
# READ
# ---------------------------------------------------------------------------
@bp.get("/")
def listar():
    texto = (request.args.get("q") or "").strip()
    ver = request.args.get("ver", "activos")

    consulta = select(Proveedor)

    if ver != "todos":
        consulta = consulta.where(Proveedor.activo.is_(True))

    if texto:
        patron = f"%{texto}%"
        consulta = consulta.where(
            or_(
                Proveedor.razon_social.like(patron),
                Proveedor.cuit.like(patron),
                Proveedor.email.like(patron),
            )
        )

    proveedores = db.session.scalars(consulta.order_by(Proveedor.razon_social)).all()

    return render_template(
        "proveedores/lista.html", proveedores=proveedores, texto=texto, ver=ver
    )


# ---------------------------------------------------------------------------
# CREATE
# ---------------------------------------------------------------------------
@bp.route("/nuevo", methods=["GET", "POST"])
def crear():
    volver = _destino_de_vuelta()

    if request.method == "GET":
        return render_template(
            "proveedores/formulario.html",
            titulo="Nuevo proveedor",
            etiqueta_boton="Crear proveedor",
            proveedor=None,
            valores={},
            errores={},
            volver=volver,
        )

    datos, errores = validar_proveedor(request.form)

    if not errores.get("cuit") and _cuit_repetido(datos["cuit"]):
        errores["cuit"] = "Ya hay un proveedor con ese CUIT"

    if errores:
        return (
            render_template(
                "proveedores/formulario.html",
                titulo="Nuevo proveedor",
                etiqueta_boton="Crear proveedor",
                proveedor=None,
                valores=request.form,
                errores=errores,
                volver=volver,
            ),
            400,
        )

    proveedor = Proveedor(**datos)
    db.session.add(proveedor)
    db.session.commit()

    flash(f"Proveedor {proveedor.razon_social} creado correctamente.", "exito")

    # Si el alta se abrió desde la pantalla de compra, se vuelve ahí con el
    # proveedor ya seleccionado: quien compra no pierde el paso.
    if volver:
        return redirect(f"{volver}?proveedor={proveedor.id}" if "?" not in volver else volver)

    return redirect(url_for("proveedores.listar"))


# ---------------------------------------------------------------------------
# UPDATE
# ---------------------------------------------------------------------------
@bp.route("/<int:id_proveedor>/editar", methods=["GET", "POST"])
def editar(id_proveedor: int):
    proveedor = _buscar_proveedor(id_proveedor)

    if request.method == "GET":
        return render_template(
            "proveedores/formulario.html",
            titulo="Editar proveedor",
            etiqueta_boton="Guardar cambios",
            proveedor=proveedor,
            valores={
                "razon_social": proveedor.razon_social,
                "cuit": proveedor.cuit or "",
                "email": proveedor.email or "",
                "telefono": proveedor.telefono or "",
                "direccion": proveedor.direccion or "",
            },
            errores={},
        )

    datos, errores = validar_proveedor(request.form)

    if not errores.get("cuit") and _cuit_repetido(datos["cuit"], excluir_id=proveedor.id):
        errores["cuit"] = "Ya hay otro proveedor con ese CUIT"

    if errores:
        return (
            render_template(
                "proveedores/formulario.html",
                titulo="Editar proveedor",
                etiqueta_boton="Guardar cambios",
                proveedor=proveedor,
                valores=request.form,
                errores=errores,
            ),
            400,
        )

    for campo, valor in datos.items():
        setattr(proveedor, campo, valor)

    db.session.commit()

    flash(f"Cambios guardados en {proveedor.razon_social}.", "exito")
    return redirect(url_for("proveedores.listar"))


# ---------------------------------------------------------------------------
# DELETE — baja lógica
# ---------------------------------------------------------------------------
@bp.route("/<int:id_proveedor>/baja", methods=["GET", "POST"])
def baja(id_proveedor: int):
    proveedor = _buscar_proveedor(id_proveedor)

    if request.method == "GET":
        return render_template("proveedores/baja.html", proveedor=proveedor)

    proveedor.activo = False
    db.session.commit()

    flash(f"Proveedor {proveedor.razon_social} dado de baja.", "exito")
    return redirect(url_for("proveedores.listar"))


@bp.post("/<int:id_proveedor>/reactivar")
def reactivar(id_proveedor: int):
    proveedor = _buscar_proveedor(id_proveedor)
    proveedor.activo = True
    db.session.commit()

    flash(f"Proveedor {proveedor.razon_social} reactivado.", "exito")
    return redirect(url_for("proveedores.listar", ver="todos"))
