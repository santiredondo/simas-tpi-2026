"""Modelos de datos del ERP.

Por ahora solo Producto, que es el módulo del Workshop 3. El resto de las
entidades (cliente, venta, movimiento de stock) están modeladas en
docs/modelado-de-procesos.md y se suman a medida que avanzan los workshops.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import CheckConstraint, Numeric
from sqlalchemy.orm import Mapped, mapped_column, relationship

from erp.extensiones import db

UNIDADES = ("UNIDAD", "KG", "LITRO", "METRO", "CAJA")


def ahora() -> datetime:
    """Fecha y hora actual en UTC, sin información de zona horaria.

    Se guarda en UTC para no depender de la zona del servidor, pero se devuelve
    "naive" (sin tzinfo) porque el tipo DATETIME de MariaDB no almacena la zona:
    si acá se devolviera una fecha con tzinfo, al leerla de la base vendría sin
    ella y compararlas lanzaría TypeError.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def a_hora_local(valor: datetime | None, formato: str = "%d/%m/%Y %H:%M") -> str:
    """Formatea una fecha guardada en UTC (sin tzinfo) en hora argentina.

    ÚNICA implementación de la conversión: la usan el filtro de plantilla
    `hora_local` y los mensajes flash de Python, para que no haya dos versiones
    que puedan discrepar. La base guarda UTC (ver `ahora()`); mostrarla tal cual
    la ADELANTA 3 horas respecto de Argentina.

    Argentina no tiene horario de verano, así que si el sistema no trae la base
    de zonas horarias (tzdata, habitual en Windows) alcanza un offset fijo de -3.
    """
    if valor is None:
        return "-"
    try:
        zona = ZoneInfo("America/Argentina/Buenos_Aires")
    except ZoneInfoNotFoundError:
        zona = timezone(timedelta(hours=-3))
    return valor.replace(tzinfo=timezone.utc).astimezone(zona).strftime(formato)


class Producto(db.Model):
    __tablename__ = "producto"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    # Código visible al usuario: es como se identifica un producto en el ERP.
    codigo: Mapped[str] = mapped_column(db.String(30), unique=True, nullable=False)
    nombre: Mapped[str] = mapped_column(db.String(150), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(db.Text)
    unidad: Mapped[str] = mapped_column(db.String(10), nullable=False, default="UNIDAD")

    # Numeric y no Float: con plata, los errores de redondeo no se perdonan.
    precio: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    stock: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    stock_minimo: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)

    # Baja lógica: un producto con ventas no puede desaparecer sin romper
    # el historial, así que se desactiva en lugar de borrarse.
    activo: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True)

    # Costo de reposición (promedio ponderado, ver servicios.confirmar_compra).
    # Acepta NULL: un producto no tiene costo hasta que se lo compra por
    # primera vez. Inventar un 0 sería mentir y falsearía el promedio.
    costo: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)

    # Días que tarda el proveedor en entregar (L en la fórmula de reposición).
    # Es un dato del producto y no una constante: la chapa y el tornillo no
    # tardan lo mismo. 7 por defecto hasta que alguien cargue el real.
    demora_reposicion_dias: Mapped[int] = mapped_column(
        db.Integer, nullable=False, default=7, server_default="7"
    )

    creado_en: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)
    actualizado_en: Mapped[datetime] = mapped_column(
        db.DateTime, default=ahora, onupdate=ahora
    )

    # Última línea de defensa: aunque falle la validación de la aplicación,
    # la base se niega a guardar un precio o un stock imposibles.
    __table_args__ = (
        CheckConstraint("precio > 0", name="chk_producto_precio"),
        CheckConstraint("costo IS NULL OR costo > 0", name="chk_producto_costo"),
        CheckConstraint("demora_reposicion_dias > 0", name="chk_producto_demora"),
        CheckConstraint("stock >= 0", name="chk_producto_stock"),
        CheckConstraint("stock_minimo >= 0", name="chk_producto_stock_minimo"),
        db.Index("idx_producto_activo", "activo"),
        db.Index("idx_producto_nombre", "nombre"),
    )

    @property
    def necesita_reposicion(self) -> bool:
        """True cuando el stock llegó o bajó del mínimo definido."""
        return self.stock <= self.stock_minimo

    def __repr__(self) -> str:
        return f"<Producto {self.codigo} — {self.nombre}>"


class Cliente(db.Model):
    __tablename__ = "cliente"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    razon_social: Mapped[str] = mapped_column(db.String(150), nullable=False)
    # CUIT o DNI. Opcional (un mostrador no siempre lo pide), pero si se carga
    # no puede repetirse: dos fichas del mismo cliente ensucian el historial.
    documento: Mapped[str | None] = mapped_column(db.String(20), unique=True)
    email: Mapped[str | None] = mapped_column(db.String(150))
    telefono: Mapped[str | None] = mapped_column(db.String(30))
    direccion: Mapped[str | None] = mapped_column(db.String(200))

    # Baja lógica, por el mismo motivo que en Producto: las ventas históricas
    # apuntan al cliente y no pueden quedar huérfanas.
    activo: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True)

    creado_en: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)
    actualizado_en: Mapped[datetime] = mapped_column(
        db.DateTime, default=ahora, onupdate=ahora
    )

    ventas: Mapped[list["Venta"]] = relationship(back_populates="cliente")

    __table_args__ = (
        db.Index("idx_cliente_activo", "activo"),
        db.Index("idx_cliente_razon", "razon_social"),
    )

    def __repr__(self) -> str:
        return f"<Cliente {self.razon_social}>"


ESTADOS_VENTA = ("BORRADOR", "CONFIRMADA", "ANULADA")


class Venta(db.Model):
    """Cabecera de una venta.

    Ciclo de vida:
        BORRADOR   se arma libremente y NO toca el stock.
        CONFIRMADA descuenta stock y queda inmutable.
        ANULADA    devuelve el stock; no borra nada.
    """

    __tablename__ = "venta"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    cliente_id: Mapped[int] = mapped_column(
        db.ForeignKey("cliente.id", ondelete="RESTRICT"), nullable=False
    )
    cliente: Mapped["Cliente"] = relationship(back_populates="ventas")

    estado: Mapped[str] = mapped_column(db.String(12), nullable=False, default="BORRADOR")
    fecha: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)
    # Se recalcula cada vez que cambian los renglones.
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    observaciones: Mapped[str | None] = mapped_column(db.String(255))

    confirmada_en: Mapped[datetime | None] = mapped_column(db.DateTime)
    anulada_en: Mapped[datetime | None] = mapped_column(db.DateTime)
    creado_en: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)

    lineas: Mapped[list["LineaVenta"]] = relationship(
        back_populates="venta",
        cascade="all, delete-orphan",  # un renglón sin su venta no significa nada
        order_by="LineaVenta.id",
    )

    __table_args__ = (db.Index("idx_venta_estado_fecha", "estado", "fecha"),)

    @property
    def editable(self) -> bool:
        """Solo un borrador admite cambios. Confirmada, es historia."""
        return self.estado == "BORRADOR"

    def recalcular_total(self) -> None:
        self.total = sum((linea.subtotal for linea in self.lineas), Decimal("0.00"))

    def __repr__(self) -> str:
        return f"<Venta #{self.id} {self.estado}>"


class LineaVenta(db.Model):
    __tablename__ = "linea_venta"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    venta_id: Mapped[int] = mapped_column(
        db.ForeignKey("venta.id", ondelete="CASCADE"), nullable=False
    )
    venta: Mapped["Venta"] = relationship(back_populates="lineas")

    producto_id: Mapped[int] = mapped_column(
        db.ForeignKey("producto.id", ondelete="RESTRICT"), nullable=False
    )
    producto: Mapped["Producto"] = relationship()

    cantidad: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # COPIA del precio al momento de agregar el renglón, no una referencia:
    # si mañana cambia el precio del producto, esta venta no se altera.
    precio_unitario: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    __table_args__ = (
        CheckConstraint("cantidad > 0", name="chk_linea_cantidad"),
        # Un producto no se repite dos veces en la misma venta.
        db.UniqueConstraint("venta_id", "producto_id", name="uq_linea_venta_producto"),
    )


# ---------------------------------------------------------------------------
# Compras: el espejo de las ventas (en vez de descontar stock, lo repone)
# ---------------------------------------------------------------------------

class Proveedor(db.Model):
    __tablename__ = "proveedor"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    razon_social: Mapped[str] = mapped_column(db.String(150), nullable=False)
    # Opcional pero único, igual que el documento del cliente: varios
    # proveedores sin CUIT conviven (NULL no choca con NULL), pero si se carga
    # no puede repetirse. Ver trampa 6.4 del HANDOFF.
    cuit: Mapped[str | None] = mapped_column(db.String(20), unique=True)
    email: Mapped[str | None] = mapped_column(db.String(150))
    telefono: Mapped[str | None] = mapped_column(db.String(30))
    direccion: Mapped[str | None] = mapped_column(db.String(200))

    # Baja lógica: las compras históricas apuntan al proveedor.
    activo: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True)

    creado_en: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)
    actualizado_en: Mapped[datetime] = mapped_column(
        db.DateTime, default=ahora, onupdate=ahora
    )

    compras: Mapped[list["Compra"]] = relationship(back_populates="proveedor")

    __table_args__ = (
        db.Index("idx_proveedor_activo", "activo"),
        db.Index("idx_proveedor_razon", "razon_social"),
    )

    def __repr__(self) -> str:
        return f"<Proveedor {self.razon_social}>"


ESTADOS_COMPRA = ("BORRADOR", "CONFIRMADA", "ANULADA")


class Compra(db.Model):
    """Cabecera de una compra.

    Ciclo de vida (el mismo que Venta):
        BORRADOR   se arma libremente y NO toca el stock.
        CONFIRMADA suma stock, actualiza el costo y queda inmutable.
        ANULADA    resta el stock; no borra nada ni recalcula el costo.
    """

    __tablename__ = "compra"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    proveedor_id: Mapped[int] = mapped_column(
        db.ForeignKey("proveedor.id", ondelete="RESTRICT"), nullable=False
    )
    proveedor: Mapped["Proveedor"] = relationship(back_populates="compras")

    estado: Mapped[str] = mapped_column(db.String(12), nullable=False, default="BORRADOR")
    fecha: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)
    # Se recalcula cada vez que cambian los renglones.
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    observaciones: Mapped[str | None] = mapped_column(db.String(255))

    confirmada_en: Mapped[datetime | None] = mapped_column(db.DateTime)
    anulada_en: Mapped[datetime | None] = mapped_column(db.DateTime)
    creado_en: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)

    lineas: Mapped[list["LineaCompra"]] = relationship(
        back_populates="compra",
        cascade="all, delete-orphan",  # un renglón sin su compra no significa nada
        order_by="LineaCompra.id",
    )

    __table_args__ = (
        CheckConstraint(
            "estado IN ('BORRADOR','CONFIRMADA','ANULADA')", name="chk_compra_estado"
        ),
        db.Index("idx_compra_estado_fecha", "estado", "fecha"),
    )

    @property
    def editable(self) -> bool:
        """Solo un borrador admite cambios. Confirmada, es historia."""
        return self.estado == "BORRADOR"

    def recalcular_total(self) -> None:
        self.total = sum((linea.subtotal for linea in self.lineas), Decimal("0.00"))

    def __repr__(self) -> str:
        return f"<Compra #{self.id} {self.estado}>"


class LineaCompra(db.Model):
    __tablename__ = "linea_compra"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    compra_id: Mapped[int] = mapped_column(
        db.ForeignKey("compra.id", ondelete="CASCADE"), nullable=False
    )
    compra: Mapped["Compra"] = relationship(back_populates="lineas")

    producto_id: Mapped[int] = mapped_column(
        db.ForeignKey("producto.id", ondelete="RESTRICT"), nullable=False
    )
    producto: Mapped["Producto"] = relationship()

    cantidad: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # COPIA congelada del costo pactado en esta compra (no sale del producto:
    # lo que se pagó hoy es un dato de la compra, no del catálogo).
    costo_unitario: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    __table_args__ = (
        CheckConstraint("cantidad > 0", name="chk_linea_compra_cantidad"),
        CheckConstraint("costo_unitario > 0", name="chk_linea_compra_costo"),
        # Un producto no se repite dos veces en la misma compra.
        db.UniqueConstraint("compra_id", "producto_id", name="uq_linea_compra_producto"),
    )


class MovimientoStock(db.Model):
    """Libro mayor del stock: cada cambio de existencias deja un asiento.

    `Producto.stock` responde "¿cuánto hay?"; esta tabla responde "¿cómo se
    llegó a ese número?". Es lo que hace auditable al sistema.
    """

    __tablename__ = "movimiento_stock"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    producto_id: Mapped[int] = mapped_column(
        db.ForeignKey("producto.id", ondelete="RESTRICT"), nullable=False
    )
    producto: Mapped["Producto"] = relationship()

    tipo: Mapped[str] = mapped_column(db.String(10), nullable=False)      # INGRESO / EGRESO / AJUSTE
    # VENTA / COMPRA / ANULACION / AJUSTE_MANUAL. La columna es VARCHAR(15):
    # no inventar valores más largos. ANULACION sirve para ventas y compras;
    # se distingue por cuál de las dos claves (venta_id / compra_id) está cargada.
    origen: Mapped[str] = mapped_column(db.String(15), nullable=False)
    # Siempre positiva: el signo lo determina `tipo`.
    cantidad: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # Foto del stock después de aplicar este movimiento.
    stock_resultante: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    venta_id: Mapped[int | None] = mapped_column(db.ForeignKey("venta.id", ondelete="SET NULL"))
    compra_id: Mapped[int | None] = mapped_column(db.ForeignKey("compra.id", ondelete="SET NULL"))
    motivo: Mapped[str | None] = mapped_column(db.String(255))
    fecha: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)

    __table_args__ = (
        CheckConstraint("cantidad > 0", name="chk_movimiento_cantidad"),
        db.Index("idx_movimiento_producto_fecha", "producto_id", "fecha"),
    )


# ---------------------------------------------------------------------------
# Usuarios y acceso al sistema
# ---------------------------------------------------------------------------

class Rol(db.Model):
    """Los permisos se asignan al rol, no a cada persona.

    Así, cambiar lo que puede hacer un puesto no obliga a modificar usuario
    por usuario.
    """

    __tablename__ = "rol"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(db.String(50), nullable=False, unique=True)
    descripcion: Mapped[str | None] = mapped_column(db.String(200))

    usuarios: Mapped[list["Usuario"]] = relationship(back_populates="rol")

    def __repr__(self) -> str:
        return f"<Rol {self.nombre}>"


class Usuario(db.Model):
    __tablename__ = "usuario"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(db.String(100), nullable=False)
    # El email es el usuario de ingreso: por eso es único y obligatorio.
    email: Mapped[str] = mapped_column(db.String(150), nullable=False, unique=True)

    # NUNCA se guarda la contraseña en texto plano: solo su hash.
    # 255 caracteres porque el algoritmo guarda método, salt y digest juntos.
    contrasena_hash: Mapped[str] = mapped_column(db.String(255), nullable=False)

    rol_id: Mapped[int] = mapped_column(
        db.ForeignKey("rol.id", ondelete="RESTRICT"), nullable=False
    )
    rol: Mapped["Rol"] = relationship(back_populates="usuarios")

    # Baja lógica: las ventas y movimientos registran quién los hizo, así que
    # un usuario no puede desaparecer sin dejar huérfano ese historial.
    activo: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True)
    fecha_alta: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)
    ultimo_acceso: Mapped[datetime | None] = mapped_column(db.DateTime)

    # --- Defensa contra fuerza bruta ---
    # Contador de intentos fallidos seguidos. Se reinicia con cada ingreso
    # exitoso; al llegar al tope, la cuenta queda bloqueada un rato.
    intentos_fallidos: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0)
    bloqueado_hasta: Mapped[datetime | None] = mapped_column(db.DateTime)

    # Las contraseñas que asigna un administrador son provisorias: el dueño de
    # la cuenta debe elegir una propia, que nadie más conozca.
    debe_cambiar_contrasena: Mapped[bool] = mapped_column(
        db.Boolean, nullable=False, default=False
    )

    @property
    def esta_bloqueado(self) -> bool:
        return self.bloqueado_hasta is not None and self.bloqueado_hasta > ahora()

    __table_args__ = (
        db.Index("idx_usuario_activo", "activo"),
        db.Index("idx_usuario_rol", "rol_id"),
    )

    def __repr__(self) -> str:
        return f"<Usuario {self.email}>"


class IntentoAcceso(db.Model):
    """Registro de auditoría: todo intento de ingreso queda asentado.

    Sirve para dos cosas que un ERP necesita: detectar ataques (muchos fallos
    seguidos desde una IP) y responder la pregunta "¿quién entró y cuándo?".

    Se guarda el email tecleado, no el usuario: los intentos contra cuentas
    inexistentes también interesan, y son los que delatan un ataque.
    """

    __tablename__ = "intento_acceso"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(db.String(150), nullable=False)
    exitoso: Mapped[bool] = mapped_column(db.Boolean, nullable=False)
    # Motivo del rechazo: CONTRASENA / INEXISTENTE / INACTIVO / BLOQUEADO
    motivo: Mapped[str | None] = mapped_column(db.String(30))
    direccion_ip: Mapped[str | None] = mapped_column(db.String(45))
    fecha: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)

    __table_args__ = (
        db.Index("idx_intento_email_fecha", "email", "fecha"),
        db.Index("idx_intento_exitoso", "exitoso"),
    )

    def __repr__(self) -> str:
        estado = "OK" if self.exitoso else f"FALLO({self.motivo})"
        return f"<IntentoAcceso {self.email} {estado}>"


class SolicitudRestablecimiento(db.Model):
    """Pedido de restablecimiento de contraseña.

    Sin servidor de correo no se puede mandar un enlace al usuario, así que el
    circuito es el de un ERP interno: la persona pide el restablecimiento, un
    administrador lo ve en el sistema, le asigna una contraseña provisoria y se
    la entrega por un canal fuera de la aplicación (en mano o por teléfono).

    Esa contraseña nace marcada como provisoria: el dueño de la cuenta está
    obligado a cambiarla en su primer ingreso, de modo que el administrador no
    termina conociendo la contraseña definitiva de nadie.
    """

    __tablename__ = "solicitud_restablecimiento"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # Se guarda el email tecleado aunque no exista la cuenta: un aluvión de
    # pedidos contra direcciones inexistentes también es una señal.
    email: Mapped[str] = mapped_column(db.String(150), nullable=False)
    usuario_id: Mapped[int | None] = mapped_column(
        db.ForeignKey("usuario.id", ondelete="SET NULL")
    )
    usuario: Mapped["Usuario | None"] = relationship(foreign_keys=[usuario_id])

    fecha: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)
    atendida: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False)
    atendida_en: Mapped[datetime | None] = mapped_column(db.DateTime)
    atendida_por_id: Mapped[int | None] = mapped_column(
        db.ForeignKey("usuario.id", ondelete="SET NULL")
    )
    atendida_por: Mapped["Usuario | None"] = relationship(foreign_keys=[atendida_por_id])

    __table_args__ = (db.Index("idx_solicitud_atendida", "atendida", "fecha"),)

    def __repr__(self) -> str:
        return f"<Solicitud {self.email} {'atendida' if self.atendida else 'pendiente'}>"


# ---------------------------------------------------------------------------
# Sugerencias de reposición (módulo de IA: la IA sugiere, la persona confirma)
# ---------------------------------------------------------------------------

ORIGENES_EXPLICACION = ("LLM", "PLANTILLA")


class SugerenciaReposicion(db.Model):
    """Propuesta de compra calculada por el sistema. NUNCA toca stock.

    Es una tabla aparte, con `aceptada` en NULL mientras nadie decide, justamente
    para que una sugerencia no pueda confundirse con una operación real: aceptar
    crea una compra en BORRADOR que la persona revisa y confirma en Compras.

    Guarda una FOTO de todas las entradas del cálculo (demanda, desvío, demora,
    z, stock...) además de los resultados: así cada número se puede reproducir
    y auditar aunque después cambien las ventas, el stock o los parámetros.
    """

    __tablename__ = "sugerencia_reposicion"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    producto_id: Mapped[int] = mapped_column(
        db.ForeignKey("producto.id", ondelete="RESTRICT"), nullable=False
    )
    producto: Mapped["Producto"] = relationship()
    fecha_calculo: Mapped[datetime] = mapped_column(db.DateTime, default=ahora)

    # --- Foto de las entradas ---
    dias_analizados: Mapped[int] = mapped_column(db.Integer, nullable=False)
    demanda_diaria: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)   # d̄
    desvio_diario: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)    # σ
    demora_dias: Mapped[int] = mapped_column(db.Integer, nullable=False)              # L
    horizonte_dias: Mapped[int] = mapped_column(db.Integer, nullable=False)           # T
    nivel_servicio: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    z: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    stock_al_calcular: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    # --- Resultados ---
    stock_seguridad: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    punto_reposicion: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    cantidad_sugerida: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    dias_hasta_quiebre: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    metodo: Mapped[str] = mapped_column(db.String(120), nullable=False)
    explicacion: Mapped[str] = mapped_column(db.Text, nullable=False)
    # LLM si la redactó el modelo de lenguaje; PLANTILLA si salió del texto fijo.
    origen_explicacion: Mapped[str] = mapped_column(db.String(10), nullable=False)

    # --- Decisión humana ---
    # NULL = pendiente · True = aceptada (generó una compra borrador) · False = rechazada
    aceptada: Mapped[bool | None] = mapped_column(db.Boolean, nullable=True)
    resuelta_en: Mapped[datetime | None] = mapped_column(db.DateTime)
    resuelta_por_id: Mapped[int | None] = mapped_column(
        db.ForeignKey("usuario.id", ondelete="SET NULL")
    )
    resuelta_por: Mapped["Usuario | None"] = relationship(foreign_keys=[resuelta_por_id])
    compra_id: Mapped[int | None] = mapped_column(
        db.ForeignKey("compra.id", ondelete="SET NULL")
    )
    compra: Mapped["Compra | None"] = relationship()

    __table_args__ = (
        CheckConstraint(
            "origen_explicacion IN ('LLM','PLANTILLA')", name="chk_sugerencia_origen"
        ),
        CheckConstraint("cantidad_sugerida >= 0", name="chk_sugerencia_cantidad"),
        db.Index("idx_sugerencia_producto_fecha", "producto_id", "fecha_calculo"),
    )

    @property
    def estado(self) -> str:
        if self.aceptada is None:
            return "PENDIENTE"
        return "ACEPTADA" if self.aceptada else "RECHAZADA"

    def __repr__(self) -> str:
        return f"<SugerenciaReposicion #{self.id} producto={self.producto_id} {self.estado}>"
