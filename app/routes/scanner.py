# app/routes/scanner.py
import logging
from flask import Blueprint, render_template, redirect, url_for, jsonify, request
from flask_login import login_required, current_user

from ..extensions import db
from ..models.producto import Producto
from ..services.tasas import TasasService

scanner_bp = Blueprint('scanner', __name__)
logger = logging.getLogger(__name__)


@scanner_bp.before_request
@login_required
def before_request():
    if not current_user.es_scanner:
        return redirect(url_for('auth.index'))


@scanner_bp.route('/')
def pantalla():
    return render_template('scanner/pantalla.html', tiempo_scanner=current_user.scanner_tiempo or 10)


@scanner_bp.route('/buscar', methods=['POST'])
def buscar():
    data = request.get_json() or {}
    codigo = (data.get('codigo') or '').strip()

    if not codigo:
        return jsonify({'success': False, 'error': 'Código vacío'})

    # Escapar comodines para el ilike (nombre)
    codigo_like = codigo.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')

    producto = Producto.query.filter(
        Producto.usuario_id == current_user.usuario_padre_id,
        Producto.activo.is_(True),
        db.or_(
            db.func.lower(Producto.codigo) == codigo.lower(),
            Producto.nombre.ilike(f'%{codigo_like}%'),
        ),
    ).first()

    if not producto:
        return jsonify({'success': False, 'error': 'Producto no encontrado'})

    tasas = TasasService.obtener_tasas(current_user.usuario_padre_id)
    tasa_actual = float(tasas.get('oficial') or 0)
    if tasa_actual <= 0:
        return jsonify({'success': False, 'error': 'Tasa no disponible'}), 503

    precio_usd = float(producto.precio_venta_usd or 0)

    return jsonify({
        'success': True,
        'nombre': producto.nombre,
        'codigo': producto.codigo,
        'precio_usd': precio_usd,
        'precio_bs': round(precio_usd * tasa_actual, 2),
        'tasa': tasa_actual,
    })