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
        productos,
        proveedores,
        reportes,
        reposicion,
        usuarios,
        ventas,
    )

    app.register_blueprint(auth.bp)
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

    @app.get("/")
    def inicio():
        from flask import redirect, url_for

        return redirect(url_for("productos.listar"))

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

    @app.template_filter("cantidad")
    def formato_cantidad(valor: Decimal | float | None) -> str:
        """Muestra 110 en lugar de 110.00, pero conserva los decimales si los hay."""
        if valor is None:
            return "-"
        numero = Decimal(valor)
        return str(numero.quantize(Decimal(1)) if numero == numero.to_integral() else numero)

    @app.cli.command("init-db")
    def init_db():
        """Crea las tablas en MariaDB: `flask --app erp init-db`"""
        with app.app_context():
            db.create_all()
        print("Tablas creadas.")

    return app
