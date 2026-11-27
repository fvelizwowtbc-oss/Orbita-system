# app/models/token_descarga.py
from datetime import datetime
from ..extensions import db

class TokenDescarga(db.Model):
    __tablename__ = 'tokens_descarga'

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    tipo = db.Column(db.String(32), nullable=False)
    expira = db.Column(db.DateTime, nullable=False)
    creado_en = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)