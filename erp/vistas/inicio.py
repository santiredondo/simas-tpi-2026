"""Tablero de inicio: GET /  (destino después del login).

La vista no calcula nada: pide a reportes.tablero() los datos que le
corresponden al rol. Lo que el rol no puede ver ni se calcula.
"""

from flask import Blueprint, g, render_template

from erp.reportes import tablero

bp = Blueprint("inicio", __name__)


@bp.get("/")
def panel():
    # El before_request global ya exigió sesión: g.usuario existe.
    datos = tablero(g.usuario.rol.nombre)
    return render_template("inicio/panel.html", **datos)
