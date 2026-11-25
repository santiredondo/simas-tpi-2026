"""Pruebas de los reportes (ventas por mes, valor del stock) y sus permisos.

Usa un período de 2020 donde no hay datos reales y mide DIFERENCIAS en el valor
del stock, así que no depende de lo que haya cargado.

Limpieza (igual que las otras suites): no borra nada. Las ventas confirmadas se
ANULAN (devuelven el stock y dejan su rastro), y el producto y el cliente de
prueba se DESACTIVAN. Las ventas de 2020 quedan anuladas, así que no alteran
ningún reporte real.

Uso:  python prueba_reportes.py
"""

import re
import sys
from datetime import date, datetime
from decimal import Decimal


from erp import crear_app
from erp.extensiones import db
from erp.modelos import Cliente, MovimientoStock, Producto, Venta
from erp.reportes import valor_stock, ventas_por_mes
from erp.servicios import agregar_linea, anular_venta, confirmar_venta

D = Decimal
CODIGO_A = "TEST-REPORTES"       # stock 10, costo 100.00  -> aporta 1000.00
CODIGO_B = "TEST-REPORTES-SC"    # stock 5, SIN costo      -> va aparte
CLIENTE = "Cliente de prueba de reportes"


def ok(numero, texto):
    print(f"  {numero:>2}. {texto}")


def csrf(cliente, ruta):
    html = cliente.get(ruta).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def ingresar(app, email, contrasena):
    c = app.test_client()
    r = c.post("/login", data={"email": email, "contrasena": contrasena, "csrf": csrf(c, "/login")})
    assert r.status_code == 302, email
    return c


def vender(id_producto, id_cliente, cantidad, fecha_utc, anular=False):
    """Venta por los servicios reales, con la fecha retrotraída (UTC, como en la base)."""
    venta = Venta(cliente_id=id_cliente, observaciones="prueba de reportes")
    db.session.add(venta)
    db.session.flush()
    agregar_linea(venta, id_producto, D(cantidad))
    confirmar_venta(venta)
    if anular:
        anular_venta(venta)
    venta.fecha = venta.confirmada_en = fecha_utc
    for m in db.session.query(MovimientoStock).filter_by(venta_id=venta.id):
        m.fecha = fecha_utc
    db.session.commit()
    return venta.id, venta.total


def limpiar(ids_ventas, ids_productos, id_cliente):
    """Anula las ventas confirmadas y desactiva producto y cliente. No borra filas."""
    db.session.rollback()
    for id_venta in ids_ventas:
        venta = db.session.get(Venta, id_venta)
        if venta is not None and venta.estado == "CONFIRMADA":
            anular_venta(venta)
    for id_producto in ids_productos:
        producto = db.session.get(Producto, id_producto)
        if producto is not None:
            producto.activo = False
    if id_cliente:
        cliente = db.session.get(Cliente, id_cliente)
        if cliente is not None:
            cliente.activo = False
    db.session.commit()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    app = crear_app()
    ids_ventas, ids_productos, id_cliente = [], [], None

    try:
        with app.app_context():
            # Restos de una corrida anterior (o interrumpida): se anulan sus ventas
            # y el producto viejo se renombra para liberar el código, que es único.
            viejo_cliente = db.session.query(Cliente).filter_by(razon_social=CLIENTE).first()
            if viejo_cliente:
                restos = [v.id for v in db.session.query(Venta).filter_by(cliente_id=viejo_cliente.id)]
                limpiar(restos, [], None)
            for codigo in (CODIGO_A, CODIGO_B):
                for viejo in db.session.query(Producto).filter_by(codigo=codigo).all():
                    viejo.codigo = f"{codigo}-OLD-{viejo.id}"
                    viejo.activo = False
            db.session.commit()

            antes = valor_stock()

            a = Producto(codigo=CODIGO_A, nombre="Prueba reportes", precio=D("1000.00"),
                         stock=D("100"), stock_minimo=D("5"), costo=D("100.00"))
            b = Producto(codigo=CODIGO_B, nombre="Prueba reportes sin costo", precio=D("1000.00"),
                         stock=D("5"), stock_minimo=D("1"), costo=None)
            cliente = viejo_cliente or Cliente(razon_social=CLIENTE)
            cliente.activo = True
            db.session.add_all([a, b, cliente])
            db.session.commit()
            ids_productos = [a.id, b.id]
            id_cliente = cliente.id

            # ------------------------------------------------------------------
            print("\n--- Valor del stock ---")
            # Las ventas de abajo descuentan stock de A: se fija al final de cada medición.
            a.stock = D("10")
            db.session.commit()
            despues = valor_stock()
            assert despues.total - antes.total == D("1000.00"), despues.total - antes.total
            ok(1, "El total suma stock × costo: el producto de prueba aporta 10 × 100.00 = 1000.00")

            assert any(p.codigo == CODIGO_B for p in despues.sin_costo)
            assert all(p.codigo != CODIGO_B for p, _ in despues.valuados)
            ok(2, "El producto sin costo va aparte y no entra en el total")

            a.activo = False
            db.session.commit()
            sin_a = valor_stock()
            assert sin_a.total == antes.total
            a.activo = True
            a.stock = D("100")
            db.session.commit()
            ok(3, "Un producto dado de baja no cuenta en el valor del stock")

            # ------------------------------------------------------------------
            print("\n--- Ventas por mes ---")
            # Local = UTC-3. 2020-04-01 01:30 UTC es el 31/03 22:30 en Argentina: es de MARZO.
            id1, t1 = vender(a.id, cliente.id, 2, datetime(2020, 4, 1, 1, 30))
            id2, t2 = vender(a.id, cliente.id, 3, datetime(2020, 3, 15, 15, 0))
            # Una venta ANULADA de marzo: no debe sumar.
            id3, _ = vender(a.id, cliente.id, 4, datetime(2020, 3, 20, 15, 0), anular=True)
            # Una de abril de verdad (mediodía local).
            id4, t4 = vender(a.id, cliente.id, 1, datetime(2020, 4, 10, 15, 0))
            ids_ventas = [id1, id2, id3, id4]
            assert t1 == D("2000.00") and t2 == D("3000.00") and t4 == D("1000.00")

            meses = {m.mes: m for m in ventas_por_mes(date(2020, 3, 1), date(2020, 4, 30))}
            assert meses["2020-03"].cantidad == 2, meses["2020-03"]
            assert meses["2020-03"].total == D("5000.00"), meses["2020-03"].total
            ok(4, "La venta anulada no suma (marzo: 2 ventas, 5000.00)")

            assert meses["2020-04"].cantidad == 1 and meses["2020-04"].total == D("1000.00")
            ok(5, "El mes se asigna en hora local: la del 31/03 22:30 (01:30 UTC del 1/4) es de marzo")

            assert isinstance(meses["2020-03"].total, Decimal)
            sola = ventas_por_mes(date(2020, 3, 31), date(2020, 3, 31))
            assert sola[0].cantidad == 1 and sola[0].total == D("2000.00")
            ok(6, "Los montos son Decimal y el rango de fechas se corta por día local")

        # ----------------------------------------------------------------------
        print("\n--- Permisos y pantallas ---")
        admin = ingresar(app, "santiago@grupo21.test", "grupo21.santiago")
        vendedor = ingresar(app, "lautaro@grupo21.test", "grupo21.lautaro")
        comprador = ingresar(app, "david@grupo21.test", "grupo21.david")

        r = admin.get("/reportes/ventas?desde=2020-03-01&hasta=2020-04-30")
        html = r.get_data(as_text=True)
        assert r.status_code == 200 and "<svg" in html and "2020-03" in html
        assert admin.get("/reportes/stock").status_code == 200
        ok(7, "ADMINISTRADOR ve los dos reportes (el de ventas incluye el gráfico SVG)")

        assert vendedor.get("/reportes/ventas").status_code == 200
        r = vendedor.get("/reportes/stock")
        assert r.status_code == 302 and "/productos" in r.headers["Location"]
        ok(8, "VENDEDOR ve ventas por mes pero no el valor del stock")

        assert comprador.get("/reportes/stock").status_code == 200
        r = comprador.get("/reportes/ventas")
        assert r.status_code == 302 and "/productos" in r.headers["Location"]
        ok(9, "COMPRADOR ve el valor del stock pero no las ventas por mes")

        anonimo = app.test_client()
        r = anonimo.get("/reportes/ventas")
        assert r.status_code == 302 and "/login" in r.headers["Location"]
        ok(10, "Sin sesión, los reportes mandan al login")

        html = admin.get("/productos/").get_data(as_text=True)
        assert "Productos activos" in html and "Valor del inventario" in html and "a reponer" in html
        ok(11, "El listado de productos muestra las 3 métricas")

    finally:
        print("\n--- Limpieza ---")
        with app.app_context():
            limpiar(ids_ventas, ids_productos, id_cliente)
        print("  Ventas anuladas y producto/cliente de prueba desactivados (no se borró nada).")

    print("\nLas 11 comprobaciones pasaron.\n")


if __name__ == "__main__":
    main()
