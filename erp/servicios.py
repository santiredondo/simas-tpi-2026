"""Reglas de negocio de las ventas y las compras.

Vive separado de las vistas a propósito: acá está el "qué pasa" (descontar
stock, registrar movimientos, validar), y en las vistas solo el "cómo se ve".
Así la lógica se puede probar sin levantar el servidor y no se duplica si
mañana se agrega una API.

Las compras son el espejo de las ventas: en lugar de descontar stock lo suman,
y además mantienen el costo del producto (promedio ponderado).
"""

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from erp.extensiones import db
from erp.modelos import (
    Compra,
    LineaCompra,
    LineaVenta,
    MovimientoStock,
    Producto,
    Venta,
    ahora,
)

CENTAVOS = Decimal("0.01")


class ErrorDeNegocio(Exception):
    """Algo que el usuario hizo mal y hay que explicarle, no un bug."""


# ---------------------------------------------------------------------------
# Armado del borrador
# ---------------------------------------------------------------------------
def agregar_linea(venta: Venta, producto_id: int, cantidad: Decimal) -> LineaVenta:
    """Agrega un renglón al borrador.

    No descuenta stock: eso pasa recién al confirmar. Pero sí avisa si la
    cantidad pedida no está disponible, para no enterarse al final.
    """
    if not venta.editable:
        raise ErrorDeNegocio("La venta ya está confirmada: no admite cambios.")

    if cantidad <= 0:
        raise ErrorDeNegocio("La cantidad debe ser mayor a 0.")

    producto = db.session.get(Producto, producto_id)
    if producto is None:
        raise ErrorDeNegocio("El producto no existe.")
    if not producto.activo:
        raise ErrorDeNegocio(f"{producto.codigo} está dado de baja y no puede venderse.")

    repetido = db.session.scalar(
        select(LineaVenta).where(
            LineaVenta.venta_id == venta.id,
            LineaVenta.producto_id == producto_id,
        )
    )
    if repetido is not None:
        raise ErrorDeNegocio(
            f"{producto.codigo} ya está en la venta. Editá la cantidad del renglón."
        )

    if producto.stock < cantidad:
        raise ErrorDeNegocio(
            f"Stock insuficiente de {producto.codigo}: "
            f"hay {producto.stock} y se piden {cantidad}."
        )

    linea = LineaVenta(
        venta_id=venta.id,
        producto_id=producto.id,
        cantidad=cantidad,
        # El precio se copia acá: la venta queda con el precio del momento.
        precio_unitario=producto.precio,
        subtotal=cantidad * producto.precio,
    )
    db.session.add(linea)
    db.session.flush()  # para que `venta.lineas` ya lo incluya al recalcular

    db.session.refresh(venta)
    venta.recalcular_total()
    db.session.commit()

    return linea


def quitar_linea(venta: Venta, linea_id: int) -> None:
    if not venta.editable:
        raise ErrorDeNegocio("La venta ya está confirmada: no admite cambios.")

    linea = db.session.get(LineaVenta, linea_id)
    if linea is None or linea.venta_id != venta.id:
        raise ErrorDeNegocio("El renglón no pertenece a esta venta.")

    db.session.delete(linea)
    db.session.flush()

    db.session.refresh(venta)
    venta.recalcular_total()
    db.session.commit()


# ---------------------------------------------------------------------------
# Confirmación — acá el stock se mueve
# ---------------------------------------------------------------------------
def confirmar_venta(venta: Venta) -> None:
    """Confirma la venta: descuenta stock y registra los movimientos.

    Todo ocurre en una sola transacción: si falla un renglón, no queda media
    venta registrada ni stock descontado a medias.
    """
    if venta.estado == "CONFIRMADA":
        raise ErrorDeNegocio("La venta ya estaba confirmada.")
    if venta.estado == "ANULADA":
        raise ErrorDeNegocio("Una venta anulada no puede confirmarse.")
    if not venta.lineas:
        raise ErrorDeNegocio("No se puede confirmar una venta sin renglones.")

    try:
        for linea in venta.lineas:
            # with_for_update bloquea la fila del producto hasta el final de la
            # transacción. Sin esto, dos ventas simultáneas leerían el mismo
            # stock y venderían más de lo que hay.
            producto = db.session.scalar(
                select(Producto).where(Producto.id == linea.producto_id).with_for_update()
            )

            if producto.stock < linea.cantidad:
                raise ErrorDeNegocio(
                    f"Stock insuficiente de {producto.codigo}: "
                    f"hay {producto.stock} y la venta pide {linea.cantidad}."
                )

            producto.stock = producto.stock - linea.cantidad

            db.session.add(
                MovimientoStock(
                    producto_id=producto.id,
                    tipo="EGRESO",
                    origen="VENTA",
                    cantidad=linea.cantidad,
                    stock_resultante=producto.stock,
                    venta_id=venta.id,
                    motivo=f"Venta #{venta.id}",
                )
            )

        venta.recalcular_total()
        venta.estado = "CONFIRMADA"
        venta.confirmada_en = ahora()

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


# ---------------------------------------------------------------------------
# Anulación — devuelve el stock, no borra nada
# ---------------------------------------------------------------------------
def anular_venta(venta: Venta) -> None:
    """Anula una venta confirmada devolviendo el stock.

    No se edita ni se borra la venta original: se generan los movimientos
    inversos, de modo que el historial muestre las dos operaciones.
    """
    if venta.estado != "CONFIRMADA":
        raise ErrorDeNegocio("Solo se puede anular una venta confirmada.")

    try:
        for linea in venta.lineas:
            producto = db.session.scalar(
                select(Producto).where(Producto.id == linea.producto_id).with_for_update()
            )

            producto.stock = producto.stock + linea.cantidad

            db.session.add(
                MovimientoStock(
                    producto_id=producto.id,
                    tipo="INGRESO",
                    origen="ANULACION",
                    cantidad=linea.cantidad,
                    stock_resultante=producto.stock,
                    venta_id=venta.id,
                    motivo=f"Anulación de venta #{venta.id}",
                )
            )

        venta.estado = "ANULADA"
        venta.anulada_en = ahora()

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


# ===========================================================================
# COMPRAS — espejo de las ventas
# ===========================================================================
def _a_centavos(valor: Decimal) -> Decimal:
    """Redondea a 2 decimales, mitad hacia arriba (el redondeo que espera un contador)."""
    return valor.quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def calcular_costo_ponderado(
    stock_previo: Decimal,
    costo_actual: Decimal | None,
    cantidad: Decimal,
    costo_unitario: Decimal,
) -> Decimal:
    """Nuevo costo del producto al ingresar `cantidad` a `costo_unitario`.

    Promedio ponderado por cantidad: lo que ya había pesa lo que hay, y lo que
    entra pesa lo que entra. Si no hay costo previo, o no había stock (el costo
    viejo ya no representa ninguna mercadería física), el costo es directamente
    el de esta compra.

    Todo en Decimal: con float, 175.00 podría salir 174.99999999.
    """
    if costo_actual is None or stock_previo <= 0:
        return _a_centavos(costo_unitario)

    valor_total = stock_previo * costo_actual + cantidad * costo_unitario
    return _a_centavos(valor_total / (stock_previo + cantidad))


def _bloquear_productos(lineas: list[LineaCompra]) -> dict[int, Producto]:
    """Bloquea las filas de los productos de la compra y las devuelve por id.

    Se bloquean en orden de id: si dos compras con los mismos productos se
    confirmaran a la vez tomándolos en distinto orden, quedarían esperándose
    mutuamente (deadlock). Con orden fijo, una espera a la otra.
    """
    productos = {}
    for producto_id in sorted({linea.producto_id for linea in lineas}):
        productos[producto_id] = db.session.scalar(
            select(Producto).where(Producto.id == producto_id).with_for_update()
        )
    return productos


# ---------------------------------------------------------------------------
# Armado del borrador
# ---------------------------------------------------------------------------
def agregar_linea_compra(
    compra: Compra, producto_id: int, cantidad: Decimal, costo_unitario: Decimal
) -> LineaCompra:
    """Agrega un renglón al borrador de compra.

    No suma stock ni toca el costo: eso pasa recién al confirmar. A diferencia
    de la venta no hay tope por stock: comprar es justamente reponerlo.
    """
    if not compra.editable:
        raise ErrorDeNegocio("La compra ya está confirmada: no admite cambios.")

    cantidad = _a_centavos(cantidad)
    costo_unitario = _a_centavos(costo_unitario)

    if cantidad <= 0:
        raise ErrorDeNegocio("La cantidad debe ser mayor a 0.")
    if costo_unitario <= 0:
        raise ErrorDeNegocio("El costo unitario debe ser mayor a 0.")

    producto = db.session.get(Producto, producto_id)
    if producto is None:
        raise ErrorDeNegocio("El producto no existe.")
    if not producto.activo:
        raise ErrorDeNegocio(f"{producto.codigo} está dado de baja y no puede comprarse.")

    repetido = db.session.scalar(
        select(LineaCompra).where(
            LineaCompra.compra_id == compra.id,
            LineaCompra.producto_id == producto_id,
        )
    )
    if repetido is not None:
        raise ErrorDeNegocio(
            f"{producto.codigo} ya está en la compra. Quitá el renglón y cargalo de nuevo."
        )

    linea = LineaCompra(
        compra_id=compra.id,
        producto_id=producto.id,
        cantidad=cantidad,
        # El costo se copia acá: la compra queda con lo que realmente se pactó.
        costo_unitario=costo_unitario,
        subtotal=_a_centavos(cantidad * costo_unitario),
    )
    db.session.add(linea)
    db.session.flush()  # para que `compra.lineas` ya lo incluya al recalcular

    db.session.refresh(compra)
    compra.recalcular_total()
    db.session.commit()

    return linea


def quitar_linea_compra(compra: Compra, linea_id: int) -> None:
    if not compra.editable:
        raise ErrorDeNegocio("La compra ya está confirmada: no admite cambios.")

    linea = db.session.get(LineaCompra, linea_id)
    if linea is None or linea.compra_id != compra.id:
        raise ErrorDeNegocio("El renglón no pertenece a esta compra.")

    db.session.delete(linea)
    db.session.flush()

    db.session.refresh(compra)
    compra.recalcular_total()
    db.session.commit()


# ---------------------------------------------------------------------------
# Confirmación — acá el stock sube y el costo se actualiza
# ---------------------------------------------------------------------------
def confirmar_compra(compra: Compra) -> None:
    """Confirma la compra: suma stock, registra los movimientos y actualiza costos.

    Todo en una sola transacción: si falla un renglón, no queda stock sumado a
    medias ni un costo promediado con mercadería que nunca ingresó.
    """
    if compra.estado == "CONFIRMADA":
        raise ErrorDeNegocio("La compra ya estaba confirmada.")
    if compra.estado == "ANULADA":
        raise ErrorDeNegocio("Una compra anulada no puede confirmarse.")
    if not compra.lineas:
        raise ErrorDeNegocio("No se puede confirmar una compra sin renglones.")

    try:
        # Se bloquea la fila: dos compras simultáneas del mismo producto
        # promediarían el costo sobre el mismo stock previo y una pisaría a la otra.
        productos = _bloquear_productos(compra.lineas)

        for linea in compra.lineas:
            producto = productos[linea.producto_id]

            stock_previo = producto.stock
            producto.costo = calcular_costo_ponderado(
                stock_previo, producto.costo, linea.cantidad, linea.costo_unitario
            )
            producto.stock = stock_previo + linea.cantidad

            db.session.add(
                MovimientoStock(
                    producto_id=producto.id,
                    tipo="INGRESO",
                    origen="COMPRA",
                    cantidad=linea.cantidad,
                    stock_resultante=producto.stock,
                    compra_id=compra.id,
                    motivo=f"Compra #{compra.id}",
                )
            )

        compra.recalcular_total()
        compra.estado = "CONFIRMADA"
        compra.confirmada_en = ahora()

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


# ---------------------------------------------------------------------------
# Anulación — resta el stock, no borra nada y NO recalcula el costo
# ---------------------------------------------------------------------------
def anular_compra(compra: Compra) -> None:
    """Anula una compra confirmada restando el stock que había ingresado.

    Si parte de esa mercadería ya se vendió, el stock no alcanza para
    devolverla y la anulación se rechaza ENTERA (no se anula "lo que se
    pueda": quedaría una compra a medias).

    El costo del producto NO se recalcula, a propósito: el promedio mezcló esta
    compra con otras y las ventas posteriores ya se hicieron con ese costo.
    "Deshacer" el promedio exigiría reconstruir la historia con datos que ya no
    están separados, y daría un costo distinto según el orden en que se anulen
    las compras. Si el costo quedó desfasado, lo corrige la próxima compra.
    """
    if compra.estado != "CONFIRMADA":
        raise ErrorDeNegocio("Solo se puede anular una compra confirmada.")

    try:
        productos = _bloquear_productos(compra.lineas)

        # Primero se verifica TODO y recién después se modifica algo.
        for linea in compra.lineas:
            producto = productos[linea.producto_id]
            if producto.stock < linea.cantidad:
                raise ErrorDeNegocio(
                    f"No se puede anular la compra #{compra.id}: de {producto.codigo} "
                    f"hay {producto.stock} y la compra ingresó {linea.cantidad}."
                )

        for linea in compra.lineas:
            producto = productos[linea.producto_id]
            producto.stock = producto.stock - linea.cantidad

            db.session.add(
                MovimientoStock(
                    producto_id=producto.id,
                    tipo="EGRESO",
                    origen="ANULACION",
                    cantidad=linea.cantidad,
                    stock_resultante=producto.stock,
                    compra_id=compra.id,
                    motivo=f"Anulación de compra #{compra.id}",
                )
            )

        compra.estado = "ANULADA"
        compra.anulada_en = ahora()

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
