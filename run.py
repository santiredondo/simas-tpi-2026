"""Punto de entrada para desarrollo:  python run.py

Variables opcionales:
  ENV_FILE  archivo de entorno a usar (p. ej. .env.demo para la base de la defensa)
  PORT      puerto del servidor (por defecto 5000)
"""

import os

from erp import crear_app

app = crear_app()

if __name__ == "__main__":
    app.run(debug=True, port=int(os.getenv("PORT", "5000")))
