# app/routes/auth.py
import os
import uuid
import secrets
import logging
from datetime import datetime, timedelta

from flask import (
    Blueprint, session, render_template, redirect, url_for,
    flash, request, current_app, jsonify,
)
from flask_mail import Message
from flask_login import login_user, logout_user, login_required, current_user

from ..extensions import db
from ..models.usuario import Usuario
from ..models.config import ConfigTasa
from ..services.tasas import TasasService
from ..utils.validators import validar_email, validar_password

auth_bp = Blueprint('auth', __name__)
logger = logging.getLogger(__name__)

ALLOWED_PERFIL_EXT = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
MAX_PERFIL_SIZE = 2 * 1024 * 1024  # 2 MB


def _generar_codigo_verificacion():
    """Código numérico de 6 dígitos criptográficamente seguro."""
    return f"{secrets.randbelow(900000) + 100000}"


def _carpeta_perfiles():
    base = current_app.config.get('UPLOAD_FOLDER')
    if not base:
        base = os.path.join(current_app.root_path, 'static', 'uploads')
    carpeta = os.path.join(base, 'perfiles')
    os.makedirs(carpeta, exist_ok=True)
    return carpeta


def _extension_permitida(filename):
    if '.' not in filename:
        return False
    ext = filename.rsplit('.', 1)[1].lower()
    return ext in ALLOWED_PERFIL_EXT


@auth_bp.route('/')
def index():
    if current_user.is_authenticated:
        if current_user.es_admin:
            return redirect(url_for('admin.dashboard'))
        if current_user.es_vendedor:
            return redirect(url_for('vendedor.ventas'))
        return redirect(url_for('user.dashboard'))
    return redirect(url_for('auth.login'))


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('auth.index'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        if not email or not password:
            flash('Email y contraseña son obligatorios', 'danger')
            return render_template('auth/login.html')

        user = Usuario.query.filter_by(email=email).first()
        if not user or not user.check_password(password):
            flash('Credenciales inválidas', 'danger')
            return render_template('auth/login.html')

        if not user.activo:
            if user.codigo_verificacion is not None:
                flash('Tu cuenta no ha sido verificada. Ingresa el código que enviamos a tu correo.', 'info')
                return redirect(url_for('auth.verificar_codigo', email=user.email))
            flash('Usuario inactivo. Contacta al administrador.', 'danger')
            return render_template('auth/login.html')

        # Bloqueo: vendedores cuyo padre no tiene suscripción vigente
        if getattr(user, 'es_vendedor', False) and user.padre:
            if not user.padre.suscripcion_vigente:
                flash('Tu cuenta está desactivada. El negocio no tiene suscripción activa.', 'danger')
                return render_template('auth/login.html')

        # Detectar si ya había sesión activa (antes de sobreescribir el token)
        sesion_previa_activa = bool(user.session_token)

        # Generar token único; invalida sesiones anteriores del mismo usuario
        nuevo_token = secrets.token_urlsafe(32)
        user.session_token = nuevo_token
        db.session.commit()
        session['session_token'] = nuevo_token

        login_user(user, remember=False)

        if sesion_previa_activa:
            flash('Se ha cerrado la sesión anterior activa en otro dispositivo.', 'warning')

        if getattr(user, 'es_scanner', False):
            return redirect(url_for('scanner.pantalla'))

        if not user.es_vendedor:
            try:
                TasasService.obtener_tasas(user.id)
            except Exception:
                logger.exception('No se pudieron obtener tasas al login')

        flash(f'¡Bienvenido, {user.nombre}!', 'success')
        next_page = request.args.get('next')
        if next_page and next_page.startswith('/'):
            return redirect(next_page)
        return redirect(url_for('auth.index'))

    return render_template('auth/login.html')


@auth_bp.route('/limpiar-sesion-robada')
def limpiar_sesion_robada():
    session.pop('sesion_robada', None)
    return 'OK'


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('auth.index'))

    if request.method == 'POST':
        nombre = request.form.get('nombre', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        telefono = request.form.get('telefono', '').strip()

        if not nombre or not email or not password:
            flash('Todos los campos obligatorios deben estar completos', 'danger')
            return render_template('auth/register.html')

        ok, msg = validar_email(email)
        if not ok:
            flash(f'Email inválido: {msg}', 'danger')
            return render_template('auth/register.html')

        ok, msg = validar_password(password)
        if not ok:
            flash(msg, 'danger')
            return render_template('auth/register.html')

        if Usuario.query.filter_by(email=email).first():
            flash('El email ya está registrado', 'danger')
            return render_template('auth/register.html')

        try:
            user = Usuario(nombre=nombre, email=email, telefono=telefono)
            user.set_password(password)

            codigo = _generar_codigo_verificacion()
            user.codigo_verificacion = codigo
            user.codigo_expira = datetime.utcnow() + timedelta(minutes=15)
            user.activo = False

            db.session.add(user)
            db.session.flush()

            tasa_actual = TasasService.obtener_tasa_bcv()
            config = ConfigTasa(
                usuario_id=user.id,
                tasa_oficial=tasa_actual,
                tasa_manual1=tasa_actual + 2,
                tasa_manual2=tasa_actual + 4,
            )
            db.session.add(config)
            db.session.commit()

            try:
                mail = current_app.extensions['mail']
                msg = Message(
                    subject="Tu Código de Verificación - Orbita System",
                    recipients=[email],
                    body=f"Tu código de verificación es: {codigo}. Expira en 15 minutos."
                )
                mail.send(msg)
                flash('Te hemos enviado un código a tu correo.', 'info')
            except Exception:
                logger.exception('Error enviando correo de verificación')
                flash('Usuario creado, pero no se pudo enviar el correo. Reenvía el código más tarde.', 'warning')

        except Exception:
            db.session.rollback()
            logger.exception('Error al registrar usuario')
            flash('Error al registrar. Intenta de nuevo más tarde.', 'danger')
            return render_template('auth/register.html')

        return redirect(url_for('auth.verificar_codigo', email=email))

    return render_template('auth/register.html')


@auth_bp.route('/logout')
@login_required
def logout():
    current_user.session_token = None
    db.session.commit()
    session.pop('session_token', None)
    logout_user()
    flash('Sesión cerrada correctamente.', 'info')
    return redirect(url_for('auth.login'))


# ============================================================
# FOTO DE PERFIL
# ============================================================
@auth_bp.route('/perfil/foto', methods=['POST'])
@login_required
def subir_foto_perfil():
    file = request.files.get('foto')
    if not file or file.filename == '':
        return jsonify({'success': False, 'error': 'No se seleccionó archivo'}), 400

    if not _extension_permitida(file.filename):
        return jsonify({'success': False, 'error': 'Formato no permitido. Usa JPG, PNG, GIF o WEBP'}), 400

    file.seek(0, os.SEEK_END)
    size = file.tell()
    file.seek(0)
    if size > MAX_PERFIL_SIZE:
        return jsonify({'success': False, 'error': f'La imagen pesa {size/1024/1024:.1f}MB. Máximo 2MB'}), 400

    ext = file.filename.rsplit('.', 1)[1].lower()
    nombre = f'user_{current_user.id}_{uuid.uuid4().hex[:8]}.{ext}'
    carpeta = _carpeta_perfiles()
    ruta_completa = os.path.join(carpeta, nombre)

    if current_user.foto_perfil:
        anterior = os.path.join(carpeta, current_user.foto_perfil)
        if os.path.exists(anterior):
            try:
                os.remove(anterior)
            except Exception:
                logger.warning('No se pudo borrar foto anterior', exc_info=True)

    file.save(ruta_completa)
    current_user.foto_perfil = nombre
    db.session.commit()

    return jsonify({
        'success': True,
        'foto': nombre,
        'url': url_for('static', filename=f'uploads/perfiles/{nombre}'),
    })


@auth_bp.route('/perfil/foto/eliminar', methods=['POST'])
@login_required
def eliminar_foto_perfil():
    if current_user.foto_perfil:
        carpeta = _carpeta_perfiles()
        ruta = os.path.join(carpeta, current_user.foto_perfil)
        if os.path.exists(ruta):
            try:
                os.remove(ruta)
            except Exception:
                logger.warning('No se pudo borrar foto', exc_info=True)
        current_user.foto_perfil = None
        db.session.commit()
    return jsonify({'success': True})


@auth_bp.route('/perfil/foto/actual', methods=['GET'])
@login_required
def foto_actual():
    if current_user.foto_perfil:
        return jsonify({
            'success': True,
            'foto': current_user.foto_perfil,
            'url': url_for('static', filename=f'uploads/perfiles/{current_user.foto_perfil}'),
        })
    return jsonify({'success': True, 'foto': None, 'url': None})


@auth_bp.route('/verificar/<email>', methods=['GET', 'POST'])
def verificar_codigo(email):
    user = Usuario.query.filter_by(email=email).first_or_404()

    if user.activo:
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        codigo_ingresado = request.form.get('codigo', '').strip()

        if (user.codigo_verificacion == codigo_ingresado
                and user.codigo_expira
                and user.codigo_expira > datetime.utcnow()):
            user.codigo_verificacion = None
            user.codigo_expira = None
            user.activo = True
            db.session.commit()
            flash('¡Cuenta verificada! Ya puedes iniciar sesión.', 'success')
            return redirect(url_for('auth.login'))
        flash('Código incorrecto o expirado. Intenta de nuevo.', 'danger')

    return render_template('auth/verificar_codigo.html', email=email)


@auth_bp.route('/reenviar-codigo/<email>', methods=['POST'])
def reenviar_codigo(email):
    user = Usuario.query.filter_by(email=email).first_or_404()

    if user.activo:
        return redirect(url_for('auth.login'))

    try:
        codigo = _generar_codigo_verificacion()
        user.codigo_verificacion = codigo
        user.codigo_expira = datetime.utcnow() + timedelta(minutes=15)
        db.session.commit()

        mail = current_app.extensions['mail']
        msg = Message(
            subject="Nuevo Código de Verificación - Orbita System",
            recipients=[email],
            body=f"Tu nuevo código de verificación es: {codigo}. Expira en 15 minutos."
        )
        mail.send(msg)
        flash('Hemos enviado un nuevo código a tu correo.', 'success')
    except Exception:
        logger.exception('Error reenviando código')
        flash('Error al enviar el correo. Intenta más tarde.', 'danger')

    return redirect(url_for('auth.verificar_codigo', email=email))