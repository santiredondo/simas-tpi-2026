"""Simulador de historial de ventas:  python simular_historial.py [--en-seco] [--demo]

Genera 90 días de ventas (y las compras necesarias para tener stock) para que
el módulo de reposición tenga datos con los que trabajar.

Cómo respeta las reglas del sistema:
  - Todo pasa por los servicios reales (agregar_linea / confirmar_venta /
    agregar_linea_compra / confirmar_compra): el stock, el libro de movimientos
    y el costo ponderado quedan coherentes, igual que si alguien hubiera operado.
  - Se procesa en orden cronológico. Si el stock no alcanza para una venta, se
    simula antes una compra (con proveedor simulado) que lo repone.
  - Las fechas se retrotraen DENTRO de la misma transacción: los servicios
    hacen commit al final, así que durante la simulación ese commit se cambia por
    un flush; se ajustan las fechas de la operación y sus movimientos; y recién
    entonces se confirma todo junto. Nunca queda una venta con fecha de hoy y
    movimientos de otro día.
  - Todo lo generado está marcado como simulado: cliente «Cliente simulado
    (datos de prueba)», proveedor «Proveedor simulado (datos de prueba)» y
    observaciones «[SIMULADO]».
  - Es determinista (semilla fija) y se niega a generar dos veces.

--en-seco: calcula y muestra el plan sin escribir nada en la base.

--demo: para la base de la defensa (erp_demo). El historial llega hasta HOY
  inclusive (hasta la hora actual) y se reparte entre los clientes y
  proveedores reales de semillas.py, sin el rótulo «simulado» ni observaciones
  de prueba, para que las pantallas se vean como un sistema en uso. Solo se
  corre sobre una base sin ventas confirmadas.
"""

import random
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from erp import crear_app
from erp.extensiones import db
from erp.modelos import (
    Cliente,
    Compra,
    MovimientoStock,
    Producto,
    Proveedor,
    Venta,
    ahora,
)
from erp.servicios import (
    agregar_linea,
    agregar_linea_compra,
    confirmar_compra,
    confirmar_venta,
)

SEMILLA = 20260101
DIAS = 90
MARCA = "[SIMULADO]"
CLIENTE_SIMULADO = "Cliente simulado (datos de prueba)"
PROVEEDOR_SIMULADO = "Proveedor simulado (datos de prueba)"

# Argentina es UTC-3 todo el año: la base guarda UTC, o sea +3 h sobre la hora local.
DESFASE_UTC = timedelta(hours=3)

# Demanda diaria de cada producto: (media, desvío, lote de compra).
# Medias DISTINTAS a propósito para que el análisis de reposición tenga casos
# variados: un producto de alta rotación, uno intermitente, uno casi parado...
PERFILES = {
    "PRD-001": (3.0, 1.5, 60),
    "PRD-002": (5.0, 2.0, 150),
    "PRD-003": (1.2, 1.0, 50),
    "PRD-004": (0.6, 0.8, 20),
    "PRD-005": (2.0, 1.2, 35),
}


@dataclass
class Operacion:
    dia: date  # día local
    hora: int  # hora local
    tipo: str  # "COMPRA" | "VENTA"
    renglones: list = field(default_factory=list)  # (codigo, cantidad)


def _utc(dia: date, hora: int, minuto: int = 0) -> datetime:
    return datetime(dia.year, dia.month, dia.day, hora, minuto) + DESFASE_UTC


def hoy_local() -> date:
    return (ahora() - DESFASE_UTC).date()


def planificar(
    stocks: dict[str, Decimal], hoy: date, incluir_hoy: bool = False, hora_actual: int = 24
) -> list[Operacion]:
    """Arma, sin tocar la base, la lista cronológica de compras y ventas.

    incluir_hoy: también simula el día de hoy, solo con horas ya transcurridas
    (nunca una venta en el futuro). Si todavía es temprano, hoy se omite.
    """
    azar = random.Random(SEMILLA)
    stock = {codigo: Decimal(valor) for codigo, valor in stocks.items()}
    plan: list[Operacion] = []

    for atras in range(DIAS, -1 if incluir_hoy else 0, -1):
        dia = hoy - timedelta(days=atras)
        if atras == 0 and hora_actual < 10:
            continue

        pedidos = []
        for codigo in sorted(PERFILES):
            if codigo not in stock:
                continue
            media, desvio, _lote = PERFILES[codigo]
            cantidad = max(0, round(azar.gauss(media, desvio)))
            if cantidad > 0:
                pedidos.append((codigo, Decimal(cantidad)))
        if not pedidos:
            continue

        # Si falta mercadería, antes de las ventas llega una compra.
        compras = []
        for codigo, cantidad in pedidos:
            if stock[codigo] < cantidad:
                lote = Decimal(PERFILES[codigo][2])
                faltante = cantidad - stock[codigo]
                bultos = (faltante / lote).to_integral_value(rounding="ROUND_CEILING")
                comprada = bultos * lote
                compras.append((codigo, comprada))
                stock[codigo] += comprada
        if compras:
            plan.append(Operacion(dia, 8, "COMPRA", compras))

        for codigo, cantidad in pedidos:
            stock[codigo] -= cantidad
        hora = azar.randint(9, 18)
        if atras == 0:
            hora = min(hora, hora_actual - 1)
        plan.append(Operacion(dia, hora, "VENTA", pedidos))

    plan.append(Operacion(hoy, 0, "FIN", [(c, q) for c, q in sorted(stock.items())]))
    return plan


# ---------------------------------------------------------------------------
# Ejecución
# ---------------------------------------------------------------------------
def _ya_simulado() -> bool:
    cliente = db.session.scalar(
        select(Cliente).where(Cliente.razon_social == CLIENTE_SIMULADO)
    )
    venta = db.session.scalar(select(Venta.id).where(Venta.observaciones == MARCA).limit(1))
    return cliente is not None or venta is not None


def _obtener_o_crear(modelo, **datos):
    campo = "razon_social"
    existente = db.session.scalar(
        select(modelo).where(getattr(modelo, campo) == datos[campo])
    )
    if existente is not None:
        return existente
    nuevo = modelo(**datos)
    db.session.add(nuevo)
    db.session.flush()
    return nuevo


def _retrotraer(operacion, momento: datetime, movimientos) -> None:
    """Pone la fecha de la operación y la de sus movimientos en el pasado."""
    operacion.fecha = momento
    operacion.creado_en = momento
    operacion.confirmada_en = momento
    for movimiento in movimientos:
        movimiento.fecha = momento


def ejecutar(plan: list[Operacion], demo: bool = False) -> tuple[int, int]:
    if demo:
        # Clientes y proveedores reales de semillas.py, repartidos de forma
        # determinista; sin marca ni observaciones.
        marca = None
        clientes = list(db.session.scalars(select(Cliente).order_by(Cliente.id)))
        proveedores = list(db.session.scalars(select(Proveedor).order_by(Proveedor.id)))
        if not clientes or not proveedores:
            raise SystemExit("Faltan clientes o proveedores: corré semillas.py primero.")
        reparto = random.Random(SEMILLA + 1)
    else:
        marca = MARCA
        clientes = [_obtener_o_crear(
            Cliente, razon_social=CLIENTE_SIMULADO, email="simulado@grupo21.test"
        )]
        proveedores = [_obtener_o_crear(
            Proveedor, razon_social=PROVEEDOR_SIMULADO, email="simulado@grupo21.test"
        )]
        reparto = random.Random(SEMILLA + 1)
    productos = {
        p.codigo: p
        for p in db.session.scalars(select(Producto).where(Producto.codigo.in_(PERFILES)))
    }

    commit_real = db.session.commit
    ventas = compras = 0

    # Los servicios llaman a commit() al terminar. Durante la simulación se
    # reemplaza por flush(): así el servicio hace su trabajo completo, se
    # corrigen las fechas, y el commit real llega después, todo en una transacción.
    db.session.commit = db.session.flush
    try:
        for operacion in plan:
            if operacion.tipo == "FIN":
                continue

            momento = _utc(operacion.dia, operacion.hora, 0 if operacion.tipo == "COMPRA" else 30)

            if operacion.tipo == "COMPRA":
                compra = Compra(proveedor_id=reparto.choice(proveedores).id, observaciones=marca)
                db.session.add(compra)
                db.session.flush()
                for codigo, cantidad in operacion.renglones:
                    producto = productos[codigo]
                    # Costo de referencia: el del producto o, si no tiene, 60 % del precio.
                    costo = producto.costo or (producto.precio * Decimal("0.60"))
                    agregar_linea_compra(compra, producto.id, cantidad, costo)
                confirmar_compra(compra)
                movimientos = db.session.scalars(
                    select(MovimientoStock).where(MovimientoStock.compra_id == compra.id)
                ).all()
                _retrotraer(compra, momento, movimientos)
                compras += 1
            else:
                venta = Venta(cliente_id=reparto.choice(clientes).id, observaciones=marca)
                db.session.add(venta)
                db.session.flush()
                for codigo, cantidad in operacion.renglones:
                    agregar_linea(venta, productos[codigo].id, cantidad)
                confirmar_venta(venta)
                movimientos = db.session.scalars(
                    select(MovimientoStock).where(MovimientoStock.venta_id == venta.id)
                ).all()
                _retrotraer(venta, momento, movimientos)
                ventas += 1

            db.session.flush()
        commit_real()
    except Exception:
        db.session.rollback()
        raise
    finally:
        del db.session.commit  # vuelve al commit verdadero

    return ventas, compras


def main() -> None:
    en_seco = "--en-seco" in sys.argv
    demo = "--demo" in sys.argv
    app = crear_app()

    with app.app_context():
        if demo and not en_seco:
            hay = db.session.scalar(select(Venta.id).where(Venta.estado == "CONFIRMADA").limit(1))
            if hay is not None:
                print("La base ya tiene ventas confirmadas: --demo solo se usa sobre una base sin ventas.")
                return
        elif _ya_simulado() and not en_seco:
            print(
                "El historial simulado ya fue generado (existe el cliente o ventas "
                f"marcadas {MARCA}). No se genera de nuevo: duplicaría las ventas."
            )
            return

        faltan = [c for c in PERFILES if db.session.scalar(select(Producto).where(Producto.codigo == c)) is None]
        if faltan:
            print(f"Faltan productos en la base ({', '.join(faltan)}). Corré semillas.py primero.")
            return

        stocks = {
            p.codigo: p.stock
            for p in db.session.scalars(select(Producto).where(Producto.codigo.in_(PERFILES)))
        }
        hora_actual = (ahora() - DESFASE_UTC).hour
        plan = planificar(stocks, hoy_local(), incluir_hoy=demo, hora_actual=hora_actual)
        n_ventas = sum(1 for o in plan if o.tipo == "VENTA")
        n_compras = sum(1 for o in plan if o.tipo == "COMPRA")
        final = plan[-1].renglones

        print(f"Plan: {n_ventas} ventas y {n_compras} compras en {DIAS} días (semilla {SEMILLA}).")
        print("Stock al terminar: " + ", ".join(f"{c}={q}" for c, q in final))

        if en_seco:
            print("--en-seco: no se escribió nada.")
            return

        ventas, compras = ejecutar(plan, demo)
        rotulo = "sin rótulo (modo demo)" if demo else f"todas marcadas {MARCA}"
        print(f"Listo: {ventas} ventas y {compras} compras simuladas, {rotulo}.")


if __name__ == "__main__":
    main()
