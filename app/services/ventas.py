# app/services/ventas.py
import logging
from decimal import Decimal, InvalidOperation

from ..extensions import db
from ..models.producto import Producto
from ..models.venta import Venta
from ..models.factura import FacturaCobrar, Abono
from ..models.caja import CajaTurno
from .tasas import TasasService
from ..utils.helpers import generar_numero_factura


logger = logging.getLogger(__name__)


class VentaError(Exception):
    pass


def _to_decimal(valor, default='0'):
    try:
        return Decimal(str(valor if valor is not None else default))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


class VentasService:

    @staticmethod
    def procesar(usuario_id, data, vendedor_id=None):
        """
        Procesa una venta multi-item. NO hace commit: el caller controla
        la transacción (así se puede envolver en una transacción mayor,
        por ejemplo para Cashea).
        """
        items = data.get('items', [])
        if not items:
            raise VentaError('No hay items en la venta')

        tasas = TasasService.obtener_tasas(usuario_id)
        tipo_venta = data.get('tipo_venta', 'contado')
        cliente_id = data.get('cliente_id')
        cliente_nombre = data.get('cliente_nombre', 'Consumidor Final')
        monto_inicial_usd = float(data.get('monto_inicial_usd', 0) or 0)
        monto_inicial_ves = float(data.get('monto_inicial_ves', 0) or 0)

        ventas_creadas = []
        total_usd = 0.0
        primera_venta_id = None

        try:
            for item in items:
                pid = item['producto_id']
                cant = _to_decimal(item['cantidad'])
                pu = _to_decimal(item['precio_usd'])
                tasa_usada = item.get('tasa_usada', tasas['activa'])

                producto = Producto.query.filter_by(id=pid, usuario_id=usuario_id).first()
                if not producto:
                    raise VentaError(f'Producto {pid} no encontrado')

                stock_actual = _to_decimal(producto.stock_actual)
                if stock_actual < cant:
                    raise VentaError(
                        f'Stock insuficiente de "{producto.nombre}". '
                        f'Disponible: {producto.stock_actual}'
                    )

                total_item = cant * pu
                total_usd += float(total_item)

                es_peso = producto.categoria in ('Carniceria', 'Charcuteria')

                if es_peso:
                    producto.stock_actual = stock_actual - cant
                else:
                    producto.stock_actual = int(stock_actual) - int(cant)

                # Descontar stock de variante si aplica
                variante_id_venta = item.get('variante_id')
                if variante_id_venta:
                    from ..models.producto import ProductoVariante
                    variante = ProductoVariante.query.filter_by(
                        id=variante_id_venta, producto_id=pid
                    ).first()
                    if variante:
                        stock_var = _to_decimal(variante.stock_actual)
                        if es_peso:
                            variante.stock_actual = stock_var - cant
                        else:
                            variante.stock_actual = int(stock_var) - int(cant)

                venta = Venta(
                    usuario_id=usuario_id,
                    producto_id=pid,
                    vendedor_id=data.get('vendedor_id') or vendedor_id,
                    cantidad=float(cant),
                    precio_usd=float(pu),
                    tasa_oficial=tasas['oficial'],
                    tasa_manual1=tasas['manual1'],
                    tasa_manual2=tasas['manual2'],
                    tasa_usada=tasa_usada,
                    total_usd=float(total_item),
                    total_oficial=float(total_item) * float(tasas['oficial']),
                    total_manual1=float(total_item) * float(tasas['manual1']),
                    total_manual2=float(total_item) * float(tasas['manual2']),
                    metodo_pago=data.get('metodo_pago', 'efectivo'),
                    observaciones=data.get('observaciones', ''),
                    tipo_venta=tipo_venta,
                    cliente_id=cliente_id,
                    cliente_nombre=cliente_nombre,
                )
                db.session.add(venta)
                db.session.flush()

                if primera_venta_id is None:
                    primera_venta_id = venta.id

                ventas_creadas.append({
                    'venta_id': venta.id,
                    'producto': producto.nombre,
                    'cantidad': float(cant),
                    'precio_usd': float(pu),
                    'total_usd': float(total_item),
                    'nombre': producto.nombre,
                })

            nro_factura = generar_numero_factura(primera_venta_id)

            for v in ventas_creadas:
                venta = db.session.get(Venta, v['venta_id'])
                venta.nro_factura = nro_factura

            tasa_venta = float(tasas.get(tasas['activa'], 0))
            total_ves = total_usd * tasa_venta

            if tipo_venta == 'contado':
                saldo_usd, saldo_ves, estado = 0, 0, 'pagado'
            else:
                saldo_usd = max(0, total_usd - monto_inicial_usd)
                saldo_ves = max(0, total_ves - monto_inicial_ves)
                estado = 'pagado' if saldo_usd <= 0.01 else 'pendiente'

            factura = FacturaCobrar(
                usuario_id=usuario_id,
                venta_id=primera_venta_id,
                cliente_id=cliente_id,
                cliente_nombre=cliente_nombre,
                tipo_venta=tipo_venta,
                total_usd=total_usd,
                total_ves=total_ves,
                saldo_usd=saldo_usd,
                saldo_ves=saldo_ves,
                estado=estado,
                nro_factura=nro_factura,
            )
            db.session.add(factura)
            db.session.flush()

            if monto_inicial_usd > 0:
                abono = Abono(
                    factura_id=factura.id,
                    monto_usd=monto_inicial_usd,
                    monto_ves=monto_inicial_ves,
                    tasa_usada=tasa_venta or 36,
                    metodo_pago='efectivo',
                    notas='Pago inicial',
                )
                db.session.add(abono)

            # Sumar a caja solo a la moneda correspondiente
            metodo = data.get('metodo_pago', 'efectivo')
            if metodo in ('efectivo', 'divisa'):
                vendedor_actual_id = data.get('vendedor_id') or vendedor_id

                if vendedor_actual_id:
                    caja_abierta = CajaTurno.query.filter_by(
                        vendedor_id=vendedor_actual_id, estado='abierta'
                    ).first()
                else:
                    caja_abierta = CajaTurno.query.filter_by(
                        usuario_id=usuario_id, vendedor_id=None, estado='abierta'
                    ).first()

                if caja_abierta:
                    if metodo == 'efectivo':
                        caja_abierta.total_ventas_efectivo_bs = (
                            _to_decimal(caja_abierta.total_ventas_efectivo_bs)
                            + _to_decimal(total_ves)
                        )
                    elif metodo == 'divisa':
                        caja_abierta.total_ventas_efectivo_usd = (
                            _to_decimal(caja_abierta.total_ventas_efectivo_usd)
                            + _to_decimal(total_usd)
                        )

            # ⚠️ SIN COMMIT: el caller decide cuándo confirmar.
            # Así se puede envolver en una transacción mayor (ej. Cashea).
            db.session.flush()

            return {
                'ventas': ventas_creadas,
                'total_usd': total_usd,
                'total_ves': total_ves,
                'nro_factura': nro_factura,
                'factura_id': factura.id,
                'tipo_venta': tipo_venta,
                'primera_venta_id': primera_venta_id,
            }

        except Exception as e:
            logger.error(f'Error procesando venta: {e}')
            if isinstance(e, VentaError):
                raise
            raise VentaError(str(e))

    @staticmethod
    def agregar_abono(factura_id, monto_usd, monto_ves, tasa_usada, metodo='efectivo', notas=''):
        factura = db.session.get(FacturaCobrar, factura_id)
        if not factura:
            return False, 'Factura no encontrada'

        try:
            monto_usd = float(monto_usd)
            monto_ves = float(monto_ves)
            tasa_usada = float(tasa_usada)
        except (ValueError, TypeError):
            return False, 'Montos inválidos'

        if monto_usd <= 0:
            return False, 'Monto debe ser mayor a 0'

        abono = Abono(
            factura_id=factura_id,
            monto_usd=round(monto_usd, 2),
            monto_ves=round(monto_ves, 2),
            tasa_usada=round(tasa_usada, 2),
            metodo_pago=metodo,
            notas=notas,
        )
        db.session.add(abono)

        factura.saldo_usd = round(max(0, float(factura.saldo_usd or 0) - monto_usd), 2)
        factura.saldo_ves = round(max(0, float(factura.saldo_ves or 0) - monto_ves), 2)

        factura.estado = 'pagado' if factura.saldo_usd < 0.01 else 'pendiente'

        db.session.commit()
        return True, None