"""Pruebas del módulo de reposición.

Cubre el cálculo (funciones puras, contra valores hechos a mano), el flujo de
la pantalla (recalcular / aceptar / rechazar) y la regla central del módulo:
LA IA SUGIERE, LA PERSONA CONFIRMA. Recalcular no toca stock ni movimientos y
aceptar deja una compra en BORRADOR sin confirmar.

NUNCA llama a la API real de Anthropic: el cliente de IA se reemplaza por uno
falso (config CLIENTE_IA) y se verifica que la función que crea el cliente real
no se invoque.

Crea sus propios datos (un producto, un cliente y un proveedor de prueba) y los
deja desactivados al terminar. Cada corrida usa un producto nuevo: el de la
corrida anterior se renombra, así su historial no contamina el cálculo.

Uso:  python prueba_reposicion.py
"""

import json
import re
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import func, select

import erp.explicacion as explicacion
from erp import crear_app
from erp.extensiones import db
from erp.modelos import (
    Cliente,
    Compra,
    MovimientoStock,
    Producto,
    Proveedor,
    SugerenciaReposicion,
    Venta,
)
from erp.reposicion import calcular, construir_serie
from erp.servicio_reposicion import hoy_local
from erp.servicios import (
    agregar_linea,
    anular_venta,
    confirmar_venta,
)

CODIGO = "TEST-REPOSICION"
CLIENTE_PRUEBA = "Cliente de prueba de reposicion"
PROVEEDOR_PRUEBA = "Proveedor de prueba de reposicion"

Z = Decimal("1.65")
D = Decimal


def ok(numero, texto):
    print(f"  {numero:>2}. {texto}")


def csrf(cliente, ruta):
    html = cliente.get(ruta).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def aviso(html, clase="error"):
    encontrado = re.search(rf'aviso--{clase}">([^<]+)', html)
    return encontrado.group(1).strip() if encontrado else None


def ingresar(app, email, contrasena):
    c = app.test_client()
    respuesta = c.post(
        "/login",
        data={"email": email, "contrasena": contrasena, "csrf": csrf(c, "/login")},
    )
    assert respuesta.status_code == 302, f"no se pudo ingresar como {email}"
    return c


# ---------------------------------------------------------------------------
# Cliente de IA falso: la prueba jamás habla con la API real
# ---------------------------------------------------------------------------
class ClienteFalso:
    """Imita anthropic.Anthropic().messages.create. `modo` decide qué devuelve."""

    def __init__(self, modo="bien"):
        self.modo = modo
        self.llamadas = 0
        self.messages = SimpleNamespace(create=self._crear)

    def _crear(self, **parametros):
        self.llamadas += 1
        if self.modo == "error":
            raise TimeoutError("la API no respondió")

        cifras = json.loads(parametros["messages"][0]["content"].split("\n", 1)[1])
        if self.modo == "cifra_inventada":
            texto = f"Conviene comprar {cifras['cantidad_sugerida']} y quedan 777 días de stock."
        else:
            texto = (
                f"Quedan {cifras['stock_actual']} unidades y se venden unas "
                f"{cifras['demanda_diaria_promedio']} por día. Con una demora de "
                f"{cifras['demora_proveedor_dias']} días, se sugiere comprar "
                f"{cifras['cantidad_sugerida']}."
            )
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=texto)])


# ---------------------------------------------------------------------------
# Datos de prueba
# ---------------------------------------------------------------------------
def preparar(app):
    """Producto nuevo (el anterior se renombra), cliente y proveedor activos."""
    with app.app_context():
        for anterior in db.session.query(Producto).filter_by(codigo=CODIGO).all():
            anterior.codigo = f"{CODIGO}-OLD-{anterior.id}"
            anterior.activo = False
        db.session.flush()

        producto = Producto(
            codigo=CODIGO,
            nombre="Producto de prueba de reposicion",
            precio=D("1000.00"),
            stock=D("0"),
            stock_minimo=D("5"),
            costo=D("50.00"),
            demora_reposicion_dias=7,
            activo=True,
        )
        db.session.add(producto)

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
        return producto.id, cliente.id, proveedor.id


def vender_en(app, id_producto, id_cliente, dias_atras, cantidad):
    """Venta confirmada por los servicios reales, con fecha de hace `dias_atras` días."""
    with app.app_context():
        venta = Venta(cliente_id=id_cliente, observaciones="prueba de reposicion")
        db.session.add(venta)
        db.session.flush()
        agregar_linea(venta, id_producto, D(cantidad))
        confirmar_venta(venta)

        # Se retrotrae la fecha de la venta y de su movimiento (mediodía local).
        dia = hoy_local() - timedelta(days=dias_atras)
        momento = datetime(dia.year, dia.month, dia.day, 15)  # 12:00 local = 15:00 UTC
        venta.fecha = venta.confirmada_en = momento
        for movimiento in db.session.scalars(
            select(MovimientoStock).where(MovimientoStock.venta_id == venta.id)
        ):
            movimiento.fecha = momento
        db.session.commit()
        return venta.id


def fijar_stock(app, id_producto, stock):
    with app.app_context():
        db.session.get(Producto, id_producto).stock = D(stock)
        db.session.commit()


def foto(app):
    """Stock de todos los productos y cantidad de movimientos: lo que no debe cambiar."""
    with app.app_context():
        stocks = {p.id: p.stock for p in db.session.scalars(select(Producto))}
        movimientos = db.session.scalar(select(func.count(MovimientoStock.id)))
        return stocks, movimientos


def sugerencias_de(app, id_producto):
    with app.app_context():
        return [
            {
                "id": s.id,
                "aceptada": s.aceptada,
                "compra_id": s.compra_id,
                "resuelta_por_id": s.resuelta_por_id,
                "resuelta_en": s.resuelta_en,
                "origen": s.origen_explicacion,
                "explicacion": s.explicacion,
                "demanda": s.demanda_diaria,
                "desvio": s.desvio_diario,
                "ss": s.stock_seguridad,
                "rop": s.punto_reposicion,
                "cantidad": s.cantidad_sugerida,
                "dias": s.dias_hasta_quiebre,
                "stock": s.stock_al_calcular,
                "metodo": s.metodo,
            }
            for s in db.session.scalars(
                select(SugerenciaReposicion)
                .where(SugerenciaReposicion.producto_id == id_producto)
                .order_by(SugerenciaReposicion.id)
            )
        ]


def recalcular(c):
    return c.post(
        "/reposicion/recalcular",
        data={"csrf": csrf(c, "/reposicion/")},
        follow_redirects=True,
    ).get_data(as_text=True)


def main() -> None:
    # Los textos de salida llevan σ, ≤, ·: forzamos UTF-8 aunque la consola sea cp1252.
    sys.stdout.reconfigure(encoding="utf-8")
    app = crear_app()
    app.config["TESTING"] = True

    # Sin clave y sin cliente inyectado: por defecto el sistema usa la plantilla.
    app.config["ANTHROPIC_API_KEY"] = ""
    app.config["CLIENTE_IA"] = None

    # Trampa: si algo intentara crear el cliente REAL de Anthropic, la prueba falla.
    creados_reales = []

    def _cliente_real_prohibido(*args, **kwargs):
        creados_reales.append(1)
        raise AssertionError("la prueba intentó crear el cliente real de Anthropic")

    explicacion._cliente_real = _cliente_real_prohibido

    id_producto, id_cliente, id_proveedor = preparar(app)
    admin = ingresar(app, "santiago@grupo21.test", "grupo21.santiago")

    # -----------------------------------------------------------------------
    print("\n--- Cálculo (funciones puras, contra valores hechos a mano) ---")

    r = calcular([D(2)] * 20, D(10), 7, Z, 30, 14)
    assert (r.demanda_diaria, r.desvio_diario, r.stock_seguridad) == (D("2.00"), D("0.00"), D("0.00"))
    assert (r.punto_reposicion, r.cantidad_sugerida, r.dias_hasta_quiebre) == (
        D("14.00"), D("64.00"), D("5.00"),
    )
    ok(1, "Demanda constante: σ=0, SS=0, ROP=2·7=14, Q=2·37−10=64, quiebre en 5 días")

    # [1,3]×7: media 2; desvíos ±1; Σ(x−x̄)² = 14; σ = √(14/13) = 1.0377
    # SS = 1.65·1.0377·√7 = 4.53 ; ROP = 14 + 4.53 = 18.53 ; Q = ⌈74 + 4.53 − 10⌉ = 69
    r = calcular([D(1), D(3)] * 7, D(10), 7, Z, 30, 14)
    assert (r.demanda_diaria, r.desvio_diario, r.stock_seguridad) == (D("2.00"), D("1.04"), D("4.53"))
    assert (r.punto_reposicion, r.cantidad_sugerida, r.dias_hasta_quiebre) == (
        D("18.53"), D("69.00"), D("5.00"),
    )
    ok(2, "Serie [1,3]×7: σ muestral=1.04, SS=4.53, ROP=18.53, Q=69 (coincide con la cuenta a mano)")

    # [2,4]×10: media 3; Σ(x−x̄)² = 20; σ = √(20/19) = 1.0260 ; SS = 4.48 ; ROP = 25.48 ; Q = ⌈111 + 4.48 − 10⌉ = 106
    r = calcular([D(2), D(4)] * 10, D(10), 7, Z, 30, 14)
    assert (r.demanda_diaria, r.stock_seguridad, r.punto_reposicion) == (D("3.00"), D("4.48"), D("25.48"))
    assert (r.cantidad_sugerida, r.dias_hasta_quiebre) == (D("106.00"), D("3.33"))
    ok(3, "Serie [2,4]×10: d̄=3, SS=4.48, ROP=25.48, Q=106, quiebre en 3.33 días")

    r = calcular([D(2)] * 20, D(500), 7, Z, 30, 14)
    assert r.suficiente and not r.hay_sugerencia
    ok(4, "Stock por encima del punto de reposición: no hay sugerencia")

    r = calcular([D(2)] * 20, D(14), 7, Z, 30, 14)
    assert r.hay_sugerencia, "con stock == ROP corresponde sugerir (es ≤)"
    ok(5, "Stock exactamente igual al punto de reposición: sí sugiere")

    r = calcular([D(2)] * 10, D(1), 7, Z, 30, 14)
    assert not r.suficiente and "Datos insuficientes" in r.motivo
    r = calcular([], D(1), 7, Z, 30, 14)
    assert not r.suficiente and "Datos insuficientes" in r.motivo
    r = calcular([D(0)] * 30, D(1), 7, Z, 30, 14)
    assert not r.suficiente and "Datos insuficientes" in r.motivo
    ok(6, "Menos de 14 días de historia, sin ventas o todo en cero: «datos insuficientes»")

    hoy = hoy_local()
    ventas = {
        hoy: D(99),                      # hoy: no cuenta (día a medias)
        hoy - timedelta(days=1): D(4),
        hoy - timedelta(days=3): D(6),
        hoy - timedelta(days=100): D(50),  # fuera de la ventana de 60 días
    }
    serie = construir_serie(ventas, hoy, 60)
    assert serie == [D(6), D(0), D(4)], serie
    ok(7, "La serie excluye hoy y lo anterior a la ventana, y rellena con ceros los días sin venta")

    # -----------------------------------------------------------------------
    print("\n--- Historial real en la base ---")

    fijar_stock(app, id_producto, 1000)
    for i in range(20):
        # 20 días con ventas alternadas de 2 y 4 unidades (hace 20..1 días).
        vender_en(app, id_producto, id_cliente, 20 - i, 2 if i % 2 == 0 else 4)

    # Una venta grande que se ANULA: su demanda no debe contar.
    id_anulada = vender_en(app, id_producto, id_cliente, 5, 50)
    with app.app_context():
        anular_venta(db.session.get(Venta, id_anulada))
        assert db.session.get(Venta, id_anulada).estado == "ANULADA"
    ok(8, "20 ventas confirmadas de 2 y 4 unidades + una venta de 50 anulada")

    # El stock queda exacto para la cuenta: 1000 − 60 = 940 → se fija en 10.
    fijar_stock(app, id_producto, 10)

    # -----------------------------------------------------------------------
    print("\n--- Recalcular (sin API key: explicación por plantilla) ---")

    stocks_antes, movimientos_antes = foto(app)
    html = recalcular(admin)
    assert aviso(html, "exito"), html[:500]
    stocks_despues, movimientos_despues = foto(app)

    assert stocks_antes == stocks_despues, "recalcular no puede tocar el stock"
    assert movimientos_antes == movimientos_despues, "recalcular no puede crear movimientos"
    ok(9, "Recalcular no cambia el stock de ningún producto ni crea movimientos")

    sugs = sugerencias_de(app, id_producto)
    assert len(sugs) == 1
    s1 = sugs[0]
    assert (s1["demanda"], s1["desvio"], s1["ss"]) == (D("3.00"), D("1.03"), D("4.48")), s1
    assert (s1["rop"], s1["cantidad"], s1["dias"], s1["stock"]) == (
        D("25.48"), D("106.00"), D("3.33"), D("10.00"),
    ), s1
    ok(10, "La sugerencia guardada coincide con la cuenta a mano (la venta anulada no cuenta)")

    assert s1["origen"] == "PLANTILLA" and s1["explicacion"]
    assert not creados_reales, "sin API key no debe crearse ningún cliente de IA"
    ok(11, "Sin ANTHROPIC_API_KEY la explicación sale de la plantilla")

    html = admin.get("/reposicion/").get_data(as_text=True)
    assert CODIGO in html and "Pendiente" in html
    ok(12, "El listado muestra la sugerencia como pendiente")

    recalcular(admin)
    sugs = sugerencias_de(app, id_producto)
    assert len(sugs) == 2 and sugs[0]["id"] == s1["id"]
    ok(13, "Recalcular de nuevo agrega una sugerencia y conserva la anterior")

    # -----------------------------------------------------------------------
    print("\n--- Aceptar: crea una compra en BORRADOR, no la confirma ---")

    vieja, vigente = sugs[0]["id"], sugs[1]["id"]

    html = admin.post(
        f"/reposicion/{vieja}/aceptar",
        data={"proveedor_id": id_proveedor, "csrf": csrf(admin, f"/reposicion/{vigente}/aceptar")},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "más reciente" in (aviso(html) or ""), aviso(html)
    ok(14, "No se puede aceptar una sugerencia desactualizada (hay una más reciente)")

    html = admin.post(
        f"/reposicion/{vigente}/aceptar",
        data={"proveedor_id": "", "csrf": csrf(admin, f"/reposicion/{vigente}/aceptar")},
    ).get_data(as_text=True)
    assert "Elegí un proveedor" in html
    ok(15, "Aceptar sin elegir proveedor se rechaza")

    stocks_antes, movimientos_antes = foto(app)
    respuesta = admin.post(
        f"/reposicion/{vigente}/aceptar",
        data={"proveedor_id": id_proveedor, "csrf": csrf(admin, f"/reposicion/{vigente}/aceptar")},
    )
    assert respuesta.status_code == 302, respuesta.status_code
    id_compra = int(respuesta.headers["Location"].rstrip("/").split("/")[-1])

    with app.app_context():
        compra = db.session.get(Compra, id_compra)
        assert compra.estado == "BORRADOR", compra.estado
        assert compra.proveedor_id == id_proveedor
        assert len(compra.lineas) == 1
        linea = compra.lineas[0]
        assert linea.producto_id == id_producto
        assert linea.cantidad == D("106.00"), linea.cantidad
        assert linea.costo_unitario == D("50.00"), linea.costo_unitario
    ok(16, f"Compra #{id_compra} en BORRADOR: cantidad 106 y costo 50.00 precargados")

    stocks_despues, movimientos_despues = foto(app)
    assert stocks_antes == stocks_despues and movimientos_antes == movimientos_despues
    ok(17, "Aceptar no cambia el stock ni crea movimientos: confirmar es otro acto")

    aceptada = [s for s in sugerencias_de(app, id_producto) if s["id"] == vigente][0]
    assert aceptada["aceptada"] is True
    assert aceptada["compra_id"] == id_compra
    assert aceptada["resuelta_en"] is not None and aceptada["resuelta_por_id"] is not None
    ok(18, "La sugerencia queda aceptada, con compra, fecha y usuario que resolvió")

    html = admin.post(
        f"/reposicion/{vigente}/aceptar",
        data={"proveedor_id": id_proveedor, "csrf": csrf(admin, "/reposicion/")},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "ya fue resuelta" in (aviso(html) or "") or "ya fue" in (aviso(html) or ""), aviso(html)
    with app.app_context():
        compras = db.session.scalar(
            select(func.count(Compra.id)).where(
                Compra.observaciones == f"Sugerencia de reposición #{vigente}"
            )
        )
        assert compras == 1, f"se duplicó la compra: {compras}"
    ok(19, "Una sugerencia resuelta no se puede aceptar de nuevo (no se duplica la compra)")

    # -----------------------------------------------------------------------
    print("\n--- Rechazar ---")

    recalcular(admin)
    pendiente = sugerencias_de(app, id_producto)[-1]
    assert pendiente["aceptada"] is None

    html = admin.post(
        f"/reposicion/{pendiente['id']}/rechazar",
        data={"csrf": csrf(admin, "/reposicion/")},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert aviso(html, "exito")
    rechazada = sugerencias_de(app, id_producto)[-1]
    assert rechazada["aceptada"] is False and rechazada["resuelta_en"] is not None
    ok(20, "Rechazar marca la sugerencia como rechazada, con fecha y usuario")

    html = admin.post(
        f"/reposicion/{pendiente['id']}/rechazar",
        data={"csrf": csrf(admin, "/reposicion/")},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "no se puede resolver de nuevo" in (aviso(html) or ""), aviso(html)
    html = admin.post(
        f"/reposicion/{pendiente['id']}/aceptar",
        data={"proveedor_id": id_proveedor, "csrf": csrf(admin, "/reposicion/")},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert aviso(html), "aceptar una rechazada debe fallar"
    ok(21, "Una sugerencia rechazada no se puede rechazar ni aceptar después")

    # -----------------------------------------------------------------------
    print("\n--- Modelo de lenguaje (siempre un cliente FALSO) ---")

    numeros_plantilla = {k: v for k, v in sugerencias_de(app, id_producto)[-1].items()
                         if k in ("demanda", "desvio", "ss", "rop", "cantidad", "dias", "stock")}

    falso = ClienteFalso("bien")
    app.config["CLIENTE_IA"] = falso
    recalcular(admin)
    con_ia = sugerencias_de(app, id_producto)[-1]
    assert falso.llamadas >= 1
    assert con_ia["origen"] == "LLM", con_ia["origen"]
    assert {k: con_ia[k] for k in numeros_plantilla} == numeros_plantilla
    assert "106" in con_ia["explicacion"]
    ok(22, "Con cliente de IA falso el origen es LLM y los números son EXACTAMENTE los mismos")

    falso = ClienteFalso("cifra_inventada")
    app.config["CLIENTE_IA"] = falso
    recalcular(admin)
    inventada = sugerencias_de(app, id_producto)[-1]
    assert inventada["origen"] == "PLANTILLA" and "777" not in inventada["explicacion"]
    ok(23, "Si el modelo inventa una cifra, se descarta su texto y se usa la plantilla")

    falso = ClienteFalso("error")
    app.config["CLIENTE_IA"] = falso
    html = recalcular(admin)
    fallida = sugerencias_de(app, id_producto)[-1]
    assert fallida["origen"] == "PLANTILLA"
    assert "TimeoutError" not in html and "no respondió" not in html
    assert {k: fallida[k] for k in numeros_plantilla} == numeros_plantilla
    ok(24, "Si la API falla, el sistema sigue con la plantilla y el error no se muestra en pantalla")

    app.config["CLIENTE_IA"] = None
    assert not creados_reales
    ok(25, "En ningún momento se creó el cliente real de la API")

    # -----------------------------------------------------------------------
    print("\n--- Permisos y CSRF (se validan en el servidor) ---")

    vendedor = ingresar(app, "lautaro@grupo21.test", "grupo21.lautaro")
    antes = len(sugerencias_de(app, id_producto))

    respuesta = vendedor.get("/reposicion/")
    assert respuesta.status_code == 302 and "/productos" in respuesta.headers["Location"]
    respuesta = vendedor.post(
        "/reposicion/recalcular", data={"csrf": csrf(vendedor, "/productos/")}
    )
    assert respuesta.status_code == 302 and "/productos" in respuesta.headers["Location"]
    assert len(sugerencias_de(app, id_producto)) == antes
    ok(26, "Un VENDEDOR no puede ver el listado ni recalcular")

    ultima = sugerencias_de(app, id_producto)[-1]["id"]
    respuesta = vendedor.get(f"/reposicion/{ultima}/aceptar")
    assert respuesta.status_code == 302 and "/productos" in respuesta.headers["Location"]
    respuesta = vendedor.post(
        f"/reposicion/{ultima}/rechazar", data={"csrf": csrf(vendedor, "/productos/")}
    )
    assert respuesta.status_code == 302 and sugerencias_de(app, id_producto)[-1]["aceptada"] is None
    ok(27, "Un VENDEDOR tampoco puede aceptar ni rechazar sugerencias")

    comprador = ingresar(app, "david@grupo21.test", "grupo21.david")
    assert comprador.get("/reposicion/").status_code == 200
    ok(28, "Un COMPRADOR sí entra al módulo")

    sin_token = admin.post("/reposicion/recalcular", data={})
    assert sin_token.status_code == 400
    sin_token = admin.post(f"/reposicion/{ultima}/rechazar", data={})
    assert sin_token.status_code == 400
    assert sugerencias_de(app, id_producto)[-1]["aceptada"] is None
    ok(29, "Sin token CSRF los POST se rechazan con 400")

    # -----------------------------------------------------------------------
    print("\n--- Limpieza ---")
    with app.app_context():
        db.session.get(Producto, id_producto).activo = False
        db.session.get(Cliente, id_cliente).activo = False
        db.session.get(Proveedor, id_proveedor).activo = False
        # El borrador que creó «Aceptar» se borra: un BORRADOR nunca tocó stock ni
        # movimientos, así que no deja rastro. Las sugerencias quedan (compra_id -> NULL).
        for sug in db.session.scalars(
            select(SugerenciaReposicion).where(SugerenciaReposicion.producto_id == id_producto)
        ):
            sug.compra_id = None
        db.session.flush()
        for compra in db.session.scalars(
            select(Compra).where(
                Compra.proveedor_id == id_proveedor, Compra.estado == "BORRADOR"
            )
        ):
            db.session.delete(compra)
        db.session.commit()
    print("  Los datos de prueba quedaron desactivados.")

    print("\nLas 29 comprobaciones pasaron.\n")


if __name__ == "__main__":
    main()
