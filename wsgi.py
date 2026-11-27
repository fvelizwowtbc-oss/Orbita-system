# wsgi.py
import os
from app import create_app
from app.extensions import db

# Creamos la aplicación usando la configuración de producción
app = create_app(os.environ.get('FLASK_ENV', 'production'))

# ---------------------------------------------------------
# CREACIÓN AUTOMÁTICA DE TABLAS
# ---------------------------------------------------------
# Esto asegura que si Render crea una base de datos nueva 
# (por ejemplo SQLite desde cero), las tablas existan.
# No borra datos existentes, solo crea las que faltan.
with app.app_context():
    db.create_all()