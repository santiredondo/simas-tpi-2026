"""Pruebas del flujo de compras y del CRUD de proveedores.

Compras es el espejo de ventas, así que esta suite sigue el mismo esquema que
prueba_ventas.py, incluidos los casos que DEBEN fallar. Además verifica el
costo por promedio ponderado y que un VENDEDOR no pueda entrar al módulo.

Crea sus propios datos (dos productos, un cliente y proveedores de prueba) para
no depender de lo que haya cargado, y los deja desactivados al terminar.

Uso:  python prueba_compras.py
"""

import re
from decimal import Decimal

from erp import crear_app
from erp.extensiones import db
from erp.modelos import Cliente, Compra, MovimientoStock, Producto, Proveedor
from erp.servicios import calcular_costo_ponderado

CODIGO_A = "TEST-COMPRAS"      # arranca con stock 10 y costo 100.00
CODIGO_B = "TEST-COMPRAS-B"    # arranca SIN costo (NULL): nunca se compró
CLIENTE_PRUEBA = "Cliente de prueba de compras"
PROVEEDOR_PRUEBA = "Proveedor de prueba automatizada"

# Proveedores que crea la prueba y que hay que limpiar entre corridas.
PROVEEDORES_DE_PRUEBA = (
    PROVEEDOR_PRUEBA, "Otro nombre de proveedor", "Proveedor sin CUIT A",
    "Proveedor sin CUIT B",
)
CUIT_DE_PRUEBA = "30-99888777-6"


def ok(numero, texto):
    print(f"  {numero:>2}. {texto}")


def csrf(cliente, ruta):
    """Extrae el token CSRF de un formulario."""
    html = cliente.get(ruta).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def aviso(html, clase="error"):
    """Devuelve el texto del mensaje flash, o None."""
    encontrado = re.search(rf'aviso--{clase}">([^<]+)', html)
    return encontrado.group(1).strip() if encontrado else None


def ingresar(app, email, contrasena):
    """Devuelve un cliente HTTP con la sesión iniciada."""
    c = app.test_client()
    respuesta = c.post(
        "/login",
        data={"email": email, "contrasena": contrasena, "csrf": csrf(c, "/login")},
    )
    assert respuesta.status_code == 302, f"no se pudo ingresar como {email}"
    return c


def preparar(app):
    """Deja productos, cliente y proveedor de prueba en un estado conocido.

    Libera también el CUIT: es ÚNICO en la base, así que si no se libera, la
    segunda corrida choca contra el de la primera.
    """
    with app.app_context():
        for razon in PROVEEDORES_DE_PRUEBA:
            for anterior in db.session.query(Proveedor).filter_by(razon_social=razon).all():
                anterior.cuit = None
                anterior.activo = False
        for anterior in db.session.query(Proveedor).filter_by(cuit=CUIT_DE_PRUEBA).all():
            anterior.cuit = None
            anterior.activo = False
        db.session.commit()

        ids = []
        for codigo, stock, costo in ((CODIGO_A, "10", "100.00"), (CODIGO_B, "0", None)):
            producto = db.session.query(Producto).filter_by(codigo=codigo).first()
            if producto is None:
                producto = Producto(codigo=codigo, nombre=f"Producto de prueba {codigo}")
                db.session.add(producto)
            producto.precio = Decimal("1000.00")
            producto.stock = Decimal(stock)
            producto.stock_minimo = Decimal("5")
            producto.costo = Decimal(costo) if costo else None
            producto.activo = True
            db.session.flush()
            ids.append(producto.id)

        cliente = db.session.query(Cliente).filter_by(razon_social=CLIENTE_PRUEBA).first()
        if cliente is None:
            cliente = Cliente(razon_social=CLIENTE_PRUEBA)
            db.session.add(cliente)
        cliente.activo = True

        proveedor = db.session.query(Proveedor).filter_by(razon_social=PROVEEDOR_PRUEBA).first()
        if proveedor is None:
            proveedor = Proveedor(razon_social=PROVEEDOR_PRUEBA)
            db.session.add(proveedor)
        proveedor.activo = True

        db.session.commit()
        return ids[0], ids[1], cliente.id, proveedor.id


def estado_producto(app, id_producto):
    """Devuelve (stock, costo) actuales leídos de la base."""
    with app.app_context():
        producto = db.session.get(Producto, id_producto)
        return producto.stock, producto.costo


def abrir_compra(c, id_proveedor, observaciones=""):
    respuesta = c.post(
        "/compras/nueva",
        data={
            "proveedor_id": id_proveedor,
            "observaciones": observaciones,
            "csrf": csrf(c, "/compras/nueva"),
        },
    )
    assert respuesta.status_code == 302, respuesta.status_code
    return int(respuesta.headers["Location"].rstrip("/").split("/")[-1])


def agregar(c, id_compra, id_producto, cantidad, costo):
    ruta = f"/compras/{id_compra}"
    return c.post(
        f"{ruta}/lineas",
        data={
            "producto_id": id_producto,
            "cantidad": cantidad,
            "costo_unitario": costo,
            "csrf": csrf(c, ruta),
        },
        follow_redirects=True,
    ).get_data(as_text=True)


def confirmar(c, id_compra):
    ruta = f"/compras/{id_compra}"
    return c.post(
        f"{ruta}/confirmar", data={"csrf": csrf(c, ruta)}, follow_redirects=True
    ).get_data(as_text=True)


def anular(c, id_compra):
    ruta = f"/compras/{id_compra}/anular"
    return c.post(ruta, data={"csrf": csrf(c, ruta)}, follow_redirects=True).get_data(
        as_text=True
    )


def main() -> None:
    app = crear_app()
    id_a, id_b, id_cliente, id_proveedor = preparar(app)

    # Compra y venta las hace el administrador; el comprador y el vendedor se
    # usan solo para verificar permisos.
    c = ingresar(app, "santiago@grupo21.test", "grupo21.santiago")

    # -----------------------------------------------------------------------
    print("\n--- CRUD de proveedores ---")

    respuesta = c.post(
        "/proveedores/nuevo",
        data={
            "razon_social": PROVEEDOR_PRUEBA + " (alta por formulario)",
            "cuit": CUIT_DE_PRUEBA,
            "email": "ventas@proveedor-prueba.test",
            "csrf": csrf(c, "/proveedores/nuevo"),
        },
    )
    assert respuesta.status_code == 302, respuesta.status_code
    ok(1, "Alta de proveedor válida")

    html = c.post(
        "/proveedores/nuevo",
        data={
            "razon_social": "Otro nombre de proveedor",
            "cuit": CUIT_DE_PRUEBA,
            "csrf": csrf(c, "/proveedores/nuevo"),
        },
    ).get_data(as_text=True)
    assert "Ya hay un proveedor con ese CUIT" in html
    ok(2, "CUIT duplicado rechazado")

    c.post(
        "/proveedores/nuevo",
        data={"razon_social": "Proveedor sin CUIT A", "csrf": csrf(c, "/proveedores/nuevo")},
    )
    respuesta = c.post(
        "/proveedores/nuevo",
        data={"razon_social": "Proveedor sin CUIT B", "csrf": csrf(c, "/proveedores/nuevo")},
    )
    assert respuesta.status_code == 302, "dos proveedores sin CUIT deben convivir"
    ok(3, "Dos proveedores sin CUIT conviven sin chocar")

    # -----------------------------------------------------------------------
    print("\n--- Abrir una compra ---")

    id_compra = abrir_compra(c, id_proveedor, "Compra de prueba automatizada")
    ok(4, f"Compra #{id_compra} abierta en estado BORRADOR")

    html = c.post(
        "/compras/nueva", data={"proveedor_id": "", "csrf": csrf(c, "/compras/nueva")}
    ).get_data(as_text=True)
    assert "Elegí un proveedor" in html
    ok(5, "No deja abrir una compra sin proveedor")

    # -----------------------------------------------------------------------
    print("\n--- Agregar productos ---")

    agregar(c, id_compra, id_a, "30", "200.00")
    assert estado_producto(app, id_a) == (Decimal("10"), Decimal("100.00")), "el borrador NO debe tocar stock ni costo"
    ok(6, "Renglón agregado — el stock y el costo siguen intactos (el borrador no los toca)")

    html = agregar(c, id_compra, id_a, "5", "200.00")
    assert "ya está en la compra" in aviso(html)
    ok(7, "Rechaza repetir el mismo producto en la compra")

    html = agregar(c, id_compra, id_b, "0", "50.00")
    assert "mayor a 0" in aviso(html)
    ok(8, "Rechaza cantidad cero")

    html = agregar(c, id_compra, id_b, "5", "0")
    assert "costo unitario debe ser mayor a 0" in aviso(html)
    ok(9, "Rechaza costo cero")

    # -----------------------------------------------------------------------
    print("\n--- Confirmar la compra ---")

    html = confirmar(c, id_compra)
    assert "confirmada" in aviso(html, "exito")
    assert estado_producto(app, id_a)[0] == Decimal("40"), estado_producto(app, id_a)
    ok(10, "Confirmada: el stock subió de 10 a 40")

    with app.app_context():
        movimientos = (
            db.session.query(MovimientoStock)
            .filter_by(compra_id=id_compra)
            .order_by(MovimientoStock.id)
            .all()
        )
        assert len(movimientos) == 1, len(movimientos)
        assert (movimientos[0].tipo, movimientos[0].origen) == ("INGRESO", "COMPRA")
        assert movimientos[0].cantidad == Decimal("30")
        assert movimientos[0].stock_resultante == Decimal("40")
        ok(11, "Quedó el movimiento INGRESO/COMPRA con stock resultante 40")

    # -----------------------------------------------------------------------
    print("\n--- Costo por promedio ponderado ---")

    costo = estado_producto(app, id_a)[1]
    assert costo == Decimal("175.00"), costo
    ok(12, "Stock 10 a $100,00 + compra de 30 a $200,00 → costo $175,00")

    # Un producto que nunca se compró no tiene costo: el primero es el de la compra.
    id_compra_b = abrir_compra(c, id_proveedor)
    assert estado_producto(app, id_b)[1] is None
    agregar(c, id_compra_b, id_b, "5", "80.50")
    confirmar(c, id_compra_b)
    assert estado_producto(app, id_b) == (Decimal("5"), Decimal("80.50")), estado_producto(app, id_b)
    ok(13, "Costo NULL: la primera compra fija el costo en $80,50")

    # Redondeo: 2.01 / 2 = 1.005 → mitad hacia arriba da 1.01 (el redondeo
    # "bancario" de Python daría 1.00).
    redondeado = calcular_costo_ponderado(
        Decimal("1"), Decimal("1.00"), Decimal("1"), Decimal("1.01")
    )
    assert redondeado == Decimal("1.01"), redondeado
    # Sin stock previo, el costo viejo no pesa: queda el de la compra.
    sin_stock = calcular_costo_ponderado(
        Decimal("0"), Decimal("999.00"), Decimal("4"), Decimal("10.00")
    )
    assert sin_stock == Decimal("10.00"), sin_stock
    ok(14, "Redondeo a 2 decimales ROUND_HALF_UP, y con stock 0 el costo viejo no pesa")

    # -----------------------------------------------------------------------
    print("\n--- Una compra confirmada es historia ---")

    html = agregar(c, id_compra, id_b, "1", "10.00")
    assert "no admite cambios" in aviso(html)
    ok(15, "Una compra confirmada ya no admite cambios")

    html = confirmar(c, id_compra)
    assert "ya estaba confirmada" in aviso(html)
    ok(16, "No se puede confirmar dos veces")

    id_vacia = abrir_compra(c, id_proveedor)
    html = confirmar(c, id_vacia)
    assert "sin renglones" in aviso(html)
    ok(17, "No se puede confirmar una compra sin renglones")

    # -----------------------------------------------------------------------
    print("\n--- Anular la compra ---")

    html = anular(c, id_compra)
    assert "anulada" in aviso(html, "exito")
    assert estado_producto(app, id_a)[0] == Decimal("10"), estado_producto(app, id_a)
    ok(18, "Anulada: el stock volvió de 40 a 10")

    with app.app_context():
        movimientos = (
            db.session.query(MovimientoStock)
            .filter_by(compra_id=id_compra)
            .order_by(MovimientoStock.id)
            .all()
        )
        pares = [(m.tipo, m.origen) for m in movimientos]
        assert pares == [("INGRESO", "COMPRA"), ("EGRESO", "ANULACION")], pares
        assert movimientos[1].stock_resultante == Decimal("10")
        ok(19, "El libro mayor quedó simétrico: INGRESO por la compra, EGRESO por la anulación")

        compra = db.session.get(Compra, id_compra)
        assert compra.estado == "ANULADA"
        assert compra.confirmada_en is not None and compra.anulada_en is not None
        ok(20, "La compra se conserva con sus dos fechas: no se borró")

    assert estado_producto(app, id_a)[1] == Decimal("175.00")
    ok(21, "El costo NO se recalcula al anular: sigue en $175,00 (decisión deliberada)")

    html = anular(c, id_compra)
    assert "Solo se puede anular una compra confirmada" in aviso(html)
    ok(22, "No se puede anular dos veces")

    # -----------------------------------------------------------------------
    print("\n--- Anular mercadería que ya se vendió ---")

    id_compra4 = abrir_compra(c, id_proveedor)
    agregar(c, id_compra4, id_a, "10", "300.00")
    confirmar(c, id_compra4)
    assert estado_producto(app, id_a) == (Decimal("20"), Decimal("237.50")), estado_producto(app, id_a)

    # En el medio se vende parte de esa mercadería (stock 20 → 5).
    respuesta = c.post(
        "/ventas/nueva",
        data={"cliente_id": id_cliente, "csrf": csrf(c, "/ventas/nueva")},
    )
    id_venta = int(respuesta.headers["Location"].rstrip("/").split("/")[-1])
    ruta_venta = f"/ventas/{id_venta}"
    c.post(
        f"{ruta_venta}/lineas",
        data={"producto_id": id_a, "cantidad": "15", "csrf": csrf(c, ruta_venta)},
    )
    c.post(f"{ruta_venta}/confirmar", data={"csrf": csrf(c, ruta_venta)})
    assert estado_producto(app, id_a)[0] == Decimal("5"), estado_producto(app, id_a)

    html = anular(c, id_compra4)
    esperado = f"No se puede anular la compra #{id_compra4}: de {CODIGO_A} hay 5.00 y la compra ingresó 10.00"
    assert aviso(html) == esperado + ".", aviso(html)
    ok(23, "Rechaza anular si el stock ya se vendió, con mensaje concreto")

    with app.app_context():
        assert db.session.get(Compra, id_compra4).estado == "CONFIRMADA"
        assert db.session.query(MovimientoStock).filter_by(compra_id=id_compra4).count() == 1
    assert estado_producto(app, id_a)[0] == Decimal("5")
    ok(24, "El rechazo es total: la compra sigue CONFIRMADA y no se movió el stock")

    # -----------------------------------------------------------------------
    print("\n--- Permisos (se validan en el servidor) ---")

    vendedor = ingresar(app, "lautaro@grupo21.test", "grupo21.lautaro")
    for ruta in ("/compras/", "/proveedores/", f"/compras/{id_compra}", "/compras/nueva"):
        respuesta = vendedor.get(ruta)
        assert respuesta.status_code == 302 and respuesta.headers["Location"].endswith(
            "/productos/"
        ), (ruta, respuesta.status_code)
        html = vendedor.get(ruta, follow_redirects=True).get_data(as_text=True)
        assert "No tenés permisos" in aviso(html), ruta
    ok(25, "Un VENDEDOR recibe acceso denegado en /compras/ y /proveedores/ escribiendo la URL")

    respuesta = vendedor.post(
        "/compras/nueva",
        data={"proveedor_id": id_proveedor, "csrf": csrf(vendedor, "/productos/")},
    )
    assert respuesta.status_code == 302 and respuesta.headers["Location"].endswith("/productos/")
    ok(26, "Tampoco puede crear una compra por POST")

    html = vendedor.get("/productos/").get_data(as_text=True)
    assert "/compras/" not in html and "/proveedores/" not in html
    ok(27, "Y su menú ni siquiera muestra los links (comodidad, no seguridad)")

    comprador = ingresar(app, "david@grupo21.test", "grupo21.david")
    assert comprador.get("/compras/").status_code == 200
    assert comprador.get("/proveedores/").status_code == 200
    ok(28, "Un COMPRADOR sí entra a compras y a proveedores")

    # -----------------------------------------------------------------------
    print("\n--- Limpieza ---")
    with app.app_context():
        # Se vuelve a dejar todo desactivado; el CUIT se libera porque es único.
        for proveedor in db.session.query(Proveedor).filter(
            Proveedor.razon_social.like(PROVEEDOR_PRUEBA + "%")
            | Proveedor.razon_social.in_(PROVEEDORES_DE_PRUEBA)
        ):
            proveedor.cuit = None
            proveedor.activo = False

        cliente = db.session.get(Cliente, id_cliente)
        cliente.activo = False

        for id_producto in (id_a, id_b):
            db.session.get(Producto, id_producto).activo = False
        db.session.commit()
    print("  Los datos de prueba quedaron desactivados.")

    print("\nLas 28 comprobaciones pasaron.\n")


if __name__ == "__main__":
    main()
