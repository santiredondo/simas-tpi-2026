"""Migración del módulo de reposición:  python migrar_reposicion.py

Igual que migrar_compras.py (trampa 6.3 del HANDOFF: create_all no agrega
columnas a tablas existentes). Agrega:

    producto.demora_reposicion_dias   INT NOT NULL DEFAULT 7   + CHECK (> 0)

y crea la tabla nueva sugerencia_reposicion.

Es idempotente: antes de cada cambio pregunta a la base si ya está hecho, así
que se puede correr dos veces sin error. La columna nueva trae DEFAULT 7, de
modo que los productos existentes quedan válidos sin reescribir nada.
"""

from sqlalchemy import inspect, text

from erp import crear_app
from erp.extensiones import db


def _tiene_columna(inspector, tabla: str, columna: str) -> bool:
    return any(c["name"] == columna for c in inspector.get_columns(tabla))


def _existe_restriccion(tabla: str, nombre: str) -> bool:
    consulta = text(
        "SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS "
        "WHERE CONSTRAINT_SCHEMA = DATABASE() "
        "AND TABLE_NAME = :tabla AND CONSTRAINT_NAME = :nombre"
    )
    return db.session.execute(consulta, {"tabla": tabla, "nombre": nombre}).scalar() > 0


def main() -> None:
    app = crear_app()

    with app.app_context():
        # 1. Tabla nueva (create_all saltea las que ya existen).
        existentes = set(inspect(db.engine).get_table_names())
        db.create_all()
        creadas = sorted(set(inspect(db.engine).get_table_names()) - existentes)
        print(f"Tablas creadas: {', '.join(creadas) if creadas else 'ninguna (ya existían)'}")

        inspector = inspect(db.engine)
        cambios = []

        # 2. producto.demora_reposicion_dias
        if not _tiene_columna(inspector, "producto", "demora_reposicion_dias"):
            db.session.execute(
                text(
                    "ALTER TABLE producto ADD COLUMN demora_reposicion_dias "
                    "INT NOT NULL DEFAULT 7"
                )
            )
            cambios.append("producto.demora_reposicion_dias")

        if not _existe_restriccion("producto", "chk_producto_demora"):
            db.session.execute(
                text(
                    "ALTER TABLE producto ADD CONSTRAINT chk_producto_demora "
                    "CHECK (demora_reposicion_dias > 0)"
                )
            )
            cambios.append("chk_producto_demora")

        db.session.commit()

        print(f"Cambios aplicados: {', '.join(cambios) if cambios else 'ninguno (ya estaba migrado)'}")
        print("Migración de reposición lista.")


if __name__ == "__main__":
    main()
