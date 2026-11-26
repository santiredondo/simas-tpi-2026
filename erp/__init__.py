"""Fábrica de la aplicación Flask.

Se usa el patrón "application factory" (crear la app dentro de una función) para
poder levantar instancias distintas: una para desarrollo y otra para los tests,
cada una con su propia configuración.
"""

from decimal import Decimal

from flask import Flask

from erp.config import Config
from erp.extensiones import db


def crear_app(config=Config) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config)

    db.init_app(app)

    # Los modelos se importan acá para que SQLAlchemy los registre antes de
    # crear las tablas.
    from erp import modelos  # noqa: F401
    from erp.modelos import a_hora_local
    from erp.vistas import (
        auth,
        clientes,
        compras,
        inicio,
        productos,
        proveedores,
        reportes,
        reposicion,
        usuarios,
        ventas,
    )

    app.register_blueprint(auth.bp)
    app.register_blueprint(inicio.bp)
    app.register_blueprint(productos.bp)
    app.register_blueprint(clientes.bp)
    app.register_blueprint(ventas.bp)
    # Compras y proveedores: cada blueprint se protege solo con su propio
    # before_request por rol (COMPRADOR / ADMINISTRADOR), ver seguridad.rol_requerido.
    app.register_blueprint(proveedores.bp)
    app.register_blueprint(compras.bp)
    app.register_blueprint(reposicion.bp)
    app.register_blueprint(reportes.bp)
    app.register_blueprint(usuarios.bp)

    from erp.seguridad import cargar_usuario_actual, token_csrf, validar_csrf

    # Rutas que se pueden ver sin haber iniciado sesión.
    PUBLICAS = {"auth.login", "auth.recuperar", "static"}
    # Rutas accesibles con la contraseña provisoria todavía sin cambiar.
    SIN_CAMBIO_PENDIENTE = {"auth.cambiar_contrasena", "auth.logout", "static"}

    @app.before_request
    def controlar_acceso():
        """Puerta de entrada única: todo pide sesión salvo lo listado arriba.

        Proteger vista por vista es frágil; alcanza con olvidarse un
        decorador en una ruta nueva para dejar una puerta abierta.
        """
        from flask import g, redirect, request, url_for

        # 1. Todo POST tiene que traer el token CSRF, incluido el login.
        if request.method == "POST":
            validar_csrf()

        cargar_usuario_actual()

        # 2. Sesión iniciada
        if request.endpoint in PUBLICAS:
            return None
        if g.usuario is None:
            return redirect(url_for("auth.login", siguiente=request.path))

        # 3. Contraseña provisoria: no se puede usar el sistema sin cambiarla.
        if g.usuario.debe_cambiar_contrasena and request.endpoint not in SIN_CAMBIO_PENDIENTE:
            return redirect(url_for("auth.cambiar_contrasena"))

        return None

    @app.context_processor
    def inyectar_csrf():
        """Deja `campo_csrf()` disponible en todas las plantillas."""
        from markupsafe import Markup

        def campo_csrf() -> Markup:
            return Markup(f'<input type="hidden" name="csrf" value="{token_csrf()}">')

        return {"campo_csrf": campo_csrf}

    @app.template_filter("pesos")
    def formato_pesos(valor: Decimal | float | None) -> str:
        """Formatea un número como moneda argentina: $18.500,00"""
        if valor is None:
            return "-"
        entero, _, decimales = f"{Decimal(valor):.2f}".partition(".")
        miles = f"{int(entero):,}".replace(",", ".")
        return f"${miles},{decimales}"

    # La conversión vive en modelos.a_hora_local: una sola implementación para
    # plantillas y mensajes flash.
    app.add_template_filter(a_hora_local, "hora_local")

    @app.template_filter("numero")
    def formato_numero(valor, decimales: int | None = None) -> str:
        """Número en formato argentino: punto de miles, coma decimal.

        decimales=None  muestra los decimales que haya (hasta 2) sin ceros de
                        relleno: 110 -> "110", 2.5 -> "2,5", 1234.5 -> "1.234,5".
        decimales=n     fija exactamente n decimales: (4.0, 1) -> "4,0".
        """
        if valor is None:
            return "-"
        numero = Decimal(str(valor))
        if decimales is None:
            numero = numero.quantize(Decimal("0.01"))
            texto = f"{numero:,.2f}"
            if "." in texto:
                texto = texto.rstrip("0").rstrip(".")
        else:
            texto = f"{numero:,.{int(decimales)}f}"
        # 1,234.5 (inglés) -> 1.234,5 (argentino)
        return texto.translate(str.maketrans(",.", ".,"))

    # Misma regla para las cantidades de stock: el nombre viejo sigue funcionando.
    app.add_template_filter(formato_numero, "cantidad")

    @app.template_filter("pesos_corto")
    def formato_pesos_corto(valor) -> str:
        """Plata abreviada para ejes y etiquetas de gráficos: $5,6 M · $729 mil."""
        if valor is None:
            return "-"
        numero = Decimal(valor)
        if numero >= 1_000_000:
            return f"${formato_numero(numero / 1_000_000, 1)} M"
        if numero >= 10_000:
            return f"${formato_numero(numero / 1000, 0)} mil"
        return f"${formato_numero(numero, 0)}"

    @app.template_filter("mes_corto")
    def formato_mes_corto(mes: str) -> str:
        """'2026-08' -> 'Ago 2026'."""
        nombres = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
        anio, _, numero_mes = mes.partition("-")
        return f"{nombres[int(numero_mes) - 1]} {anio}"

    @app.template_global("rotulos_grafico")
    def rotulos_grafico(meses: list) -> list[tuple[str, str]]:
        """[(mes_corto, aclaracion)] de cada barra: 'Nov 2026', 'al 26'."""
        from erp.reportes import aclaracion_mes, hoy_local, primera_venta_local

        hoy, primera = hoy_local(), primera_venta_local()
        primer = meses[0].mes if meses else ""
        return [(formato_mes_corto(m.mes), aclaracion_mes(m.mes, hoy, primera, primer)) for m in meses]

    @app.template_filter("sin_meses_vacios_iniciales")
    def sin_meses_vacios_iniciales(meses: list) -> list:
        """Quita los meses en $0 anteriores a la primera venta (no aportan nada al gráfico)."""
        for i, m in enumerate(meses):
            if m.total > 0:
                return list(meses[i:])
        return list(meses)

    @app.cli.command("init-db")
    def init_db():
        """Crea las tablas en MariaDB: `flask --app erp init-db`"""
        with app.app_context():
            db.create_all()
        print("Tablas creadas.")

    return app
