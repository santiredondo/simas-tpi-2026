"""Acceso a datos y flujo de las sugerencias de reposición.

Separa dos cosas: el CÁLCULO (erp/reposicion.py, puro) y esto, que lee ventas de
la base, guarda sugerencias y gestiona la decisión humana.

REGLA QUE NO SE NEGOCIA: la IA sugiere, la persona confirma. Nada de este módulo
modifica `producto.stock`, inserta movimientos ni confirma una compra:

  - recalcular() solo INSERTA filas en sugerencia_reposicion.
  - aceptar_sugerencia() crea una compra en BORRADOR; confirmarla es un acto
    explícito de la persona en el módulo Compras.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from flask import current_app
from sqlalchemy import func, select

from erp.explicacion import explicar
from erp.extensiones import db
from erp.modelos import (
    Compra,
    MovimientoStock,
    Producto,
    Proveedor,
    SugerenciaReposicion,
    Venta,
    a_hora_local,
    ahora,
)
from erp.reposicion import METODO, Calculo, calcular, construir_serie
from erp.servicios import ErrorDeNegocio, agregar_linea_compra


def hoy_local() -> date:
    """Fecha de hoy en Argentina (las ventas se agrupan por día local)."""
    return date.fromisoformat(a_hora_local(ahora(), "%Y-%m-%d"))


@dataclass
class ResumenRecalculo:
    sugerencias: list[SugerenciaReposicion] = field(default_factory=list)
    sin_sugerencia: list[tuple[Producto, str]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Lectura de la demanda
# ---------------------------------------------------------------------------
def demanda_por_dia(producto_id: int, hoy: date, n_dias: int) -> dict[date, Decimal]:
    """Unidades vendidas por día (hora local), solo de ventas CONFIRMADAS.

    Se parte de los movimientos EGRESO/VENTA unidos a la venta y se exige que la
    venta siga CONFIRMADA: una venta anulada deja su egreso en el libro (más un
    ingreso por la anulación) pero esa demanda nunca se concretó, y contarla
    inflaría el ritmo de consumo.
    """
    # Un día de margen hacia atrás: el filtro fino por día local lo hace
    # construir_serie; acá solo se acota la consulta.
    desde = datetime.combine(hoy - timedelta(days=n_dias + 1), datetime.min.time())

    movimientos = db.session.execute(
        select(MovimientoStock.fecha, MovimientoStock.cantidad)
        .join(Venta, MovimientoStock.venta_id == Venta.id)
        .where(
            MovimientoStock.producto_id == producto_id,
            MovimientoStock.tipo == "EGRESO",
            MovimientoStock.origen == "VENTA",
            Venta.estado == "CONFIRMADA",
            MovimientoStock.fecha >= desde,
        )
    ).all()

    por_dia: dict[date, Decimal] = {}
    for fecha, cantidad in movimientos:
        dia = date.fromisoformat(a_hora_local(fecha, "%Y-%m-%d"))
        por_dia[dia] = por_dia.get(dia, Decimal("0")) + cantidad
    return por_dia


def evaluar_producto(producto: Producto, hoy: date | None = None) -> Calculo:
    """Corre el cálculo para un producto con los parámetros de la configuración."""
    config = current_app.config
    hoy = hoy or hoy_local()
    n_dias = config["REPOSICION_DIAS_ANALISIS"]

    serie = construir_serie(demanda_por_dia(producto.id, hoy, n_dias), hoy, n_dias)
    return calcular(
        serie,
        producto.stock,
        producto.demora_reposicion_dias,
        config["REPOSICION_Z"],
        config["REPOSICION_HORIZONTE_DIAS"],
        config["REPOSICION_MIN_DIAS_HISTORIA"],
    )


# ---------------------------------------------------------------------------
# Recalcular: solo inserta sugerencias, nunca borra las anteriores
# ---------------------------------------------------------------------------
def recalcular(
    productos: list[Producto] | None = None, hoy: date | None = None
) -> ResumenRecalculo:
    """Genera sugerencias nuevas. No borra las anteriores (queda el historial).

    No toca stock, costos ni movimientos: lo único que escribe son filas de
    `sugerencia_reposicion`. Un producto sin sugerencia (stock suficiente o
    datos insuficientes) no genera fila; se informa en el resumen.
    """
    config = current_app.config
    hoy = hoy or hoy_local()

    if productos is None:
        productos = db.session.scalars(
            select(Producto).where(Producto.activo.is_(True)).order_by(Producto.codigo)
        ).all()

    resumen = ResumenRecalculo()

    try:
        for producto in productos:
            calculo = evaluar_producto(producto, hoy)

            if not calculo.suficiente:
                resumen.sin_sugerencia.append((producto, calculo.motivo))
                continue
            if not calculo.hay_sugerencia:
                resumen.sin_sugerencia.append(
                    (
                        producto,
                        f"Stock suficiente: {calculo.dias_hasta_quiebre} días de cobertura "
                        f"y el stock está por encima del punto de reposición "
                        f"({calculo.punto_reposicion}).",
                    )
                )
                continue

            sugerencia = SugerenciaReposicion(
                producto_id=producto.id,
                producto=producto,
                fecha_calculo=ahora(),
                dias_analizados=calculo.dias_analizados,
                demanda_diaria=calculo.demanda_diaria,
                desvio_diario=calculo.desvio_diario,
                demora_dias=producto.demora_reposicion_dias,
                horizonte_dias=config["REPOSICION_HORIZONTE_DIAS"],
                nivel_servicio=config["REPOSICION_NIVEL_SERVICIO"],
                z=config["REPOSICION_Z"],
                stock_al_calcular=producto.stock,
                stock_seguridad=calculo.stock_seguridad,
                punto_reposicion=calculo.punto_reposicion,
                cantidad_sugerida=calculo.cantidad_sugerida,
                dias_hasta_quiebre=calculo.dias_hasta_quiebre,
                metodo=METODO,
                explicacion="",
                origen_explicacion="PLANTILLA",
            )
            # La explicación se redacta DESPUÉS de fijar las cifras y no puede
            # modificarlas: explicar() solo lee la sugerencia.
            sugerencia.explicacion, sugerencia.origen_explicacion = explicar(
                sugerencia, config
            )
            db.session.add(sugerencia)
            resumen.sugerencias.append(sugerencia)

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return resumen


# ---------------------------------------------------------------------------
# Consulta para el listado
# ---------------------------------------------------------------------------
def ultimas_sugerencias() -> list[SugerenciaReposicion]:
    """La sugerencia más reciente de cada producto activo, la más urgente primero."""
    ultima = (
        select(func.max(SugerenciaReposicion.id))
        .group_by(SugerenciaReposicion.producto_id)
        .scalar_subquery()
    )
    return db.session.scalars(
        select(SugerenciaReposicion)
        .join(Producto, SugerenciaReposicion.producto_id == Producto.id)
        .where(SugerenciaReposicion.id.in_(ultima), Producto.activo.is_(True))
        .order_by(SugerenciaReposicion.dias_hasta_quiebre, Producto.codigo)
    ).all()


# ---------------------------------------------------------------------------
# Decisión humana
# ---------------------------------------------------------------------------
def _bloquear_pendiente(id_sugerencia: int) -> SugerenciaReposicion:
    """Trae la sugerencia con la fila bloqueada y verifica que siga pendiente.

    El bloqueo evita que dos personas (o dos clics) resuelvan la misma
    sugerencia a la vez y se creen dos compras.
    """
    sugerencia = db.session.scalar(
        select(SugerenciaReposicion)
        .where(SugerenciaReposicion.id == id_sugerencia)
        .with_for_update()
    )
    if sugerencia is None:
        raise ErrorDeNegocio("La sugerencia no existe.")
    if sugerencia.aceptada is not None:
        raise ErrorDeNegocio(
            f"La sugerencia #{sugerencia.id} ya fue "
            f"{'aceptada' if sugerencia.aceptada else 'rechazada'}: no se puede resolver de nuevo."
        )
    return sugerencia


def aceptar_sugerencia(
    id_sugerencia: int,
    usuario_id: int,
    proveedor_id: int,
    costo_unitario: Decimal | None = None,
) -> Compra:
    """Acepta la sugerencia: crea una compra en BORRADOR. NO la confirma.

    La compra queda con la cantidad sugerida y el costo del producto
    precargado (o el que se indique si el producto aún no tiene costo). Stock y
    costo del producto no cambian: eso ocurre recién cuando la persona revisa la
    compra y la confirma en Compras.
    """
    try:
        sugerencia = _bloquear_pendiente(id_sugerencia)

        mas_reciente = db.session.scalar(
            select(func.max(SugerenciaReposicion.id)).where(
                SugerenciaReposicion.producto_id == sugerencia.producto_id
            )
        )
        if mas_reciente != sugerencia.id:
            raise ErrorDeNegocio(
                "Hay una sugerencia más reciente para este producto: "
                "trabajá con esa, la anterior quedó desactualizada."
            )

        proveedor = db.session.get(Proveedor, proveedor_id)
        if proveedor is None or not proveedor.activo:
            raise ErrorDeNegocio("Elegí un proveedor activo.")

        producto = sugerencia.producto
        if not producto.activo:
            raise ErrorDeNegocio(f"{producto.codigo} está dado de baja y no puede comprarse.")

        costo = costo_unitario if costo_unitario is not None else producto.costo
        if costo is None or costo <= 0:
            raise ErrorDeNegocio(
                f"{producto.codigo} todavía no tiene costo registrado: indicá el costo unitario."
            )

        compra = Compra(
            proveedor_id=proveedor.id,
            observaciones=f"Sugerencia de reposición #{sugerencia.id}",
        )
        db.session.add(compra)
        db.session.flush()  # para tener compra.id

        sugerencia.aceptada = True
        sugerencia.resuelta_en = ahora()
        sugerencia.resuelta_por_id = usuario_id
        sugerencia.compra_id = compra.id

        # agregar_linea_compra hace el commit: el borrador, su renglón y la marca
        # de "aceptada" se guardan juntos, o ninguno si algo falla antes.
        agregar_linea_compra(compra, producto.id, sugerencia.cantidad_sugerida, costo)
        return compra
    except Exception:
        db.session.rollback()
        raise


def rechazar_sugerencia(id_sugerencia: int, usuario_id: int) -> None:
    try:
        sugerencia = _bloquear_pendiente(id_sugerencia)
        sugerencia.aceptada = False
        sugerencia.resuelta_en = ahora()
        sugerencia.resuelta_por_id = usuario_id
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
