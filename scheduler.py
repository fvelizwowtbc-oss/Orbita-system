# scheduler.py
import os
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from app.extensions import db
from app.models.config import ConfigTasa
from app.services.tasas import TasasService

logger = logging.getLogger(__name__)


def actualizar_tasas_globales(app):
    """
    Obtiene la tasa del BCV y la actualiza para TODOS los usuarios.
    TODO el cuerpo (try y except) va dentro del app_context.
    """
    with app.app_context():
        try:
            logger.info("⏰ [SCHEDULER] Iniciando actualización automática de tasas...")

            nueva_tasa = TasasService.obtener_tasa_bcv(force=True)
            logger.info(f"🔎 [SCHEDULER] Tasa obtenida del BCV: {nueva_tasa}")

            if not nueva_tasa or nueva_tasa <= 0:
                logger.warning("⚠️ [SCHEDULER] No se pudo obtener una tasa válida.")
                return

            configs = ConfigTasa.query.filter_by(modo_tasa='auto').all()

            actualizados = 0
            for config in configs:
                if float(config.tasa_oficial or 0) != float(nueva_tasa):
                    config.tasa_oficial = nueva_tasa
                    config.fuente_oficial = 'BCV (Auto)'
                    actualizados += 1

            db.session.commit()
            logger.info(
                f"✅ [SCHEDULER] Tasa actualizada a {nueva_tasa}. "
                f"Usuarios afectados: {actualizados}"
            )

        except Exception as e:
            # ✅ El rollback TAMBIÉN va dentro del app_context
            try:
                db.session.rollback()
            except Exception as rollback_error:
                logger.error(f"⚠️ [SCHEDULER] No se pudo hacer rollback: {rollback_error}")
            logger.exception(f"❌ [SCHEDULER] Error actualizando tasas: {e}")


def iniciar_scheduler(app):
    """Inicia el planificador de tareas en segundo plano."""
    if app.debug and os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
        return

    scheduler = BackgroundScheduler()

    scheduler.add_job(
        func=actualizar_tasas_globales,
        trigger="cron",
        args=[app],
        minute=0,
        id='actualizar_tasa_bcv',
        replace_existing=True,
        misfire_grace_time=300,  # Si se salta una hora, la ejecuta hasta 5 min después
    )

    scheduler.start()
    logger.info(
        "🚀 [SCHEDULER] Programador iniciado. "
        "La tasa se actualizará cada hora en punto."
    )