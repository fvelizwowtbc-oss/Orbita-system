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
    Recibe 'app' como argumento para asegurar el contexto.
    """
    # ✅ FORZAR EL CONTEXTO DE LA APP
    with app.app_context():
        logger.info("⏰ [SCHEDULER] Iniciando actualización automática de tasas...")
        try:
            # 1. Consultar la tasa a internet
            nueva_tasa = TasasService.obtener_tasa_bcv(force=True)
            logger.info(f"🔎 [SCHEDULER] Tasa obtenida del BCV: {nueva_tasa}")
            
            if not nueva_tasa or nueva_tasa <= 0:
                logger.warning("⚠️ [SCHEDULER] No se pudo obtener una tasa válida.")
                return

            # 2. Buscar usuarios en modo 'auto'
            configs = ConfigTasa.query.filter_by(modo_tasa='auto').all()
            
            actualizados = 0
            for config in configs:
                # Solo actualizamos si realmente cambió la tasa
                if float(config.tasa_oficial or 0) != float(nueva_tasa):
                    config.tasa_oficial = nueva_tasa
                    config.fuente_oficial = 'BCV (Auto)'
                    actualizados += 1
            
            db.session.commit()
            logger.info(f"✅ [SCHEDULER] Tasa actualizada a {nueva_tasa}. Usuarios afectados: {actualizados}")

        except Exception as e:
            db.session.rollback()
            logger.exception(f"❌ [SCHEDULER] Error actualizando tasas: {e}")

def iniciar_scheduler(app):
    """Inicia el planificador de tareas en segundo plano."""
    # Evitamos que se ejecute doble si Flask está en modo debug
    if app.debug and os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
        return

    scheduler = BackgroundScheduler()
    
    # ✅ Programar la tarea pasándole 'app' para el contexto
    scheduler.add_job(
        func=actualizar_tasas_globales,
        trigger="cron",
        args=[app],  # <--- IMPORTANTE: Le pasamos la app
        minute=0, 
        id='actualizar_tasa_bcv',
        replace_existing=True
    )
    
    scheduler.start()
    logger.info("🚀 [SCHEDULER] Programador iniciado. La tasa se actualizará cada hora en punto.")