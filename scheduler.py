# scheduler.py
import os
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from app.extensions import db
from app.models.config import ConfigTasa
from app.services.tasas import TasasService

logger = logging.getLogger(__name__)

def actualizar_tasas_globales():
    """
    Obtiene la tasa del BCV y la actualiza para TODOS los usuarios
    que tengan el modo de tasa en 'auto'.
    """
    logger.info("⏰ [SCHEDULER] Iniciando actualización automática de tasas...")
    try:
        nueva_tasa = TasasService.obtener_tasa_bcv(force=True)
        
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
        logger.info(f"✅ [SCHEDULER] Tasa actualizada a {nueva_tasa}. Usuarios afectados: {actualizados}")

    except Exception as e:
        db.session.rollback()
        logger.exception(f"❌ [SCHEDULER] Error actualizando tasas: {e}")

def iniciar_scheduler(app):
    """Inicia el planificador de tareas en segundo plano."""
    # Evitamos que se ejecute doble si Flask está en modo debug (por el reloader)
    if app.debug and os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
        return

    scheduler = BackgroundScheduler()
    
    # Configurar para que se ejecute cada hora en punto (minuto 0)
    scheduler.add_job(
        func=actualizar_tasas_globales,
        trigger="cron",
        minute=0, 
        id='actualizar_tasa_bcv',
        replace_existing=True
    )
    
    scheduler.start()
    logger.info("🚀 [SCHEDULER] Programador iniciado. La tasa se actualizará cada hora en punto.")