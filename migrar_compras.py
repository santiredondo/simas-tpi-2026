"""Migración del módulo de compras:  python migrar_compras.py

Por qué existe: `db.create_all()` crea las tablas que faltan pero NO agrega
columnas a las que ya existen (trampa 6.3 del HANDOFF). Compras necesita
dos columnas nuevas en tablas con datos reales:

    producto.costo                 DECIMAL(12,2) NULL   + CHECK (costo IS NULL OR costo > 0)
    movimiento_stock.compra_id     INT NULL             + FK a compra ON DELETE SET NULL

y tres tablas nuevas: proveedor, compra, linea_compra.

Es idempotente: antes de cada cambio pregunta a la base si ya está hecho, así
que se puede correr dos veces (o diez) sin error. No borra ni reescribe datos:
todo lo que agrega acepta NULL, de modo que las filas existentes siguen válidas.
"""

from sqlalchemy import inspect, text

from erp import crear_app
from erp.extensiones import db


def _tiene_columna(inspector, tabla: str, columna: str) -> bool:
    return any(c["name"] == columna for c in inspector.get_columns(tabla))


def _existe_restriccion(tabla: str, nombre: str) -> bool:
    """True si la tabla ya tiene un CHECK o una FK con ese nombre."""
    consulta = text(
        "SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS "
        "WHERE CONSTRAINT_SCHEMA = DATABASE() "
        "AND TABLE_NAME = :tabla AND CONSTRAINT_NAME = :nombre"
    )
    return db.session.execute(consulta, {"tabla": tabla, "nombre": nombre}).scalar() > 0


def main() -> None:
    app = crear_app()

    with app.app_context():
        # 1. Tablas nuevas. Va PRIMERO porque la FK de movimiento_stock.compra_id
        #    apunta a `compra`, que tiene que existir antes. create_all saltea las
        #    tablas que ya están, así que no toca nada de lo existente.
        existentes = set(inspect(db.engine).get_table_names())
        db.create_all()
        creadas = sorted(set(inspect(db.engine).get_table_names()) - existentes)
        print(f"Tablas creadas: {', '.join(creadas) if creadas else 'ninguna (ya existían)'}")

        # El inspector cachea: se vuelve a crear para ver el estado actual.
        inspector = inspect(db.engine)
        cambios = []

        # 2. producto.costo — acepta NULL: no hay costo hasta la primera compra.
        if not _tiene_columna(inspector, "producto", "costo"):
            db.session.execute(text("ALTER TABLE producto ADD COLUMN costo DECIMAL(12,2) NULL"))
            cambios.append("producto.costo")

        if not _existe_restriccion("producto", "chk_producto_costo"):
            db.session.execute(
                text(
                    "ALTER TABLE producto ADD CONSTRAINT chk_producto_costo "
                    "CHECK (costo IS NULL OR costo > 0)"
                )
            )
            cambios.append("chk_producto_costo")

        # 3. movimiento_stock.compra_id — igual que venta_id: SET NULL, porque el
        #    libro de movimientos no debe impedir nada ni perderse por eso.
        if not _tiene_columna(inspector, "movimiento_stock", "compra_id"):
            db.session.execute(
                text("ALTER TABLE movimiento_stock ADD COLUMN compra_id INT NULL")
            )
            cambios.append("movimiento_stock.compra_id")

        if not _existe_restriccion("movimiento_stock", "fk_movimiento_compra"):
            db.session.execute(
                text(
                    "ALTER TABLE movimiento_stock ADD CONSTRAINT fk_movimiento_compra "
                    "FOREIGN KEY (compra_id) REFERENCES compra(id) ON DELETE SET NULL"
                )
            )
            cambios.append("fk_movimiento_compra")

        db.session.commit()

        print(f"Cambios aplicados: {', '.join(cambios) if cambios else 'ninguno (ya estaba migrado)'}")
        print("Migración de compras lista.")


if __name__ == "__main__":
    main()
