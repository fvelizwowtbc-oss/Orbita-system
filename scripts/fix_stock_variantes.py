#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Script único para corregir el stock de productos con variantes.

Qué hace:
  1. Sincroniza producto.stock_actual = suma(variantes.stock_actual) para
     todos los productos que tengan variantes activas.
  2. Reporta productos con variantes cuyo stock del padre no cuadra.
  3. Reporta (sin modificar) ventas recientes con variante_id para que
     verifiques manualmente si el descuento se aplicó.
  4. Todo en una sola transacción: si algo falla, hace rollback.

Uso:
    python scripts/fix_stock_variantes.py --dry-run    # solo muestra, no guarda
    python scripts/fix_stock_variantes.py --apply      # aplica cambios

Recomendación:
    1. Haz backup de la BD antes.
    2. Corre primero con --dry-run.
    3. Si el reporte es correcto, corre con --apply.
"""

import argparse
import os
import sys
from datetime import datetime, timedelta

# Asegurar que el root del proyecto esté en sys.path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import create_app
from app.extensions import db
from app.models.producto import Producto, ProductoVariante
from app.models.venta import Venta
from sqlalchemy import func


def _to_float(v):
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def sincronizar_stock_padres(dry_run=True):
    """Recalcula producto.stock_actual = suma de variantes activas."""
    print('\n' + '=' * 70)
    print('  1. SINCRONIZAR STOCK DE PADRES CON SUS VARIANTES')
    print('=' * 70)

    productos = Producto.query.all()
    total = len(productos)
    con_variantes = 0
    desincronizados = 0
    cambios = []

    for p in productos:
        variantes = ProductoVariante.query.filter_by(
            producto_id=p.id, activo=True
        ).all()

        if not variantes:
            continue  # producto sin variantes: no tocar

        con_variantes += 1
        suma = sum(_to_float(v.stock_actual) for v in variantes)
        actual = _to_float(p.stock_actual)

        if abs(actual - suma) > 0.0001:
            desincronizados += 1
            cambios.append({
                'producto_id': p.id,
                'nombre': p.nombre,
                'codigo': p.codigo,
                'antes': actual,
                'despues': suma,
                'num_variantes': len(variantes),
            })
            if not dry_run:
                p.stock_actual = suma

    print(f'Productos totales:             {total}')
    print(f'Productos con variantes:       {con_variantes}')
    print(f'Productos desincronizados:     {desincronizados}')

    if cambios:
        print('\nDetalle de cambios:')
        print(f'  {"ID":>6}  {"CODIGO":<15}  {"NOMBRE":<30}  {"ANTES":>10}  {"DESPUES":>10}  VARS')
        print(f'  {"-"*6}  {"-"*15}  {"-"*30}  {"-"*10}  {"-"*10}  ----')
        for c in cambios:
            print(
                f'  {c["producto_id"]:>6}  {str(c["codigo"] or "")[:15]:<15}  '
                f'{c["nombre"][:30]:<30}  {c["antes"]:>10.2f}  '
                f'{c["despues"]:>10.2f}  {c["num_variantes"]:>4}'
            )

    if dry_run:
        print('\n⚠️  DRY-RUN: no se guardó nada. Usa --apply para aplicar.')
    else:
        db.session.commit()
        print(f'\n✅ Se actualizaron {desincronizados} productos.')

    return desincronizados


def reportar_ventas_con_variante(dias=30):
    """Reporta ventas recientes con variante_id (solo lectura)."""
    print('\n' + '=' * 70)
    print(f'  2. VENTAS CON VARIANTE (últimos {dias} días) — SOLO REPORTE')
    print('=' * 70)

    desde = datetime.utcnow() - timedelta(days=dias)

    try:
        ventas = Venta.query.filter(
            Venta.variante_id.isnot(None),
            Venta.creado_en >= desde,
            Venta.estado != 'cancelada',
        ).order_by(Venta.creado_en.desc()).all()
    except Exception as e:
        print(f'⚠️  No se pudo consultar Venta.variante_id: {e}')
        print('   (Verifica que el modelo Venta tenga el campo variante_id)')
        return 0

    if not ventas:
        print(f'No hay ventas con variante en los últimos {dias} días.')
        return 0

    print(f'Total: {len(ventas)} ventas con variante.')
    print('\nEstas ventas YA descontaron stock (asumiendo el fix aplicado).')
    print('Revisa si las cantidades cuadran con tu inventario actual:\n')
    print(f'  {"FECHA":<17}  {"FACTURA":<12}  {"PRODUCTO":<25}  {"VARIANTE_ID":>10}  {"CANT":>6}')
    print(f'  {"-"*17}  {"-"*12}  {"-"*25}  {"-"*10}  {"-"*6}')

    for v in ventas[:50]:  # limitar a 50 para no inundar consola
        fecha = v.creado_en.strftime('%Y-%m-%d %H:%M') if v.creado_en else '—'
        prod = v.producto.nombre[:25] if v.producto else '—'
        print(
            f'  {fecha:<17}  {str(v.nro_factura or "")[:12]:<12}  '
            f'{prod:<25}  {v.variante_id:>10}  {_to_float(v.cantidad):>6.2f}'
        )

    if len(ventas) > 50:
        print(f'  ... y {len(ventas) - 50} más.')

    return len(ventas)


def reportar_variantes_huerfanas():
    """Reporta variantes cuyo producto padre no existe o está inactivo."""
    print('\n' + '=' * 70)
    print('  3. VARIANTES ACTIVAS DE PRODUCTOS PADRE INACTIVOS/ELIMINADOS')
    print('=' * 70)

    huerfanas = db.session.query(ProductoVariante).join(
        Producto, ProductoVariante.producto_id == Producto.id
    ).filter(
        ProductoVariante.activo.is_(True),
        Producto.activo.is_(False),
    ).all()

    if not huerfanas:
        print('No hay variantes activas de productos inactivos. ✅')
        return 0

    print(f'Encontradas {len(huerfanas)} variantes activas de productos inactivos:')
    for v in huerfanas[:20]:
        print(
            f'  Variante ID {v.id} "{v.nombre}" (producto_id={v.producto_id}, '
            f'stock={_to_float(v.stock_actual):.2f})'
        )
    if len(huerfanas) > 20:
        print(f'  ... y {len(huerfanas) - 20} más.')

    print('\n💡 Estas variantes no afectan el inventario visible, pero ocupan stock.')
    print('   Considera desactivarlas si el producto padre está descontinuado.')

    return len(huerfanas)


def main():
    parser = argparse.ArgumentParser(
        description='Corrige el stock de productos con variantes.'
    )
    parser.add_argument(
        '--apply', action='store_true',
        help='Aplicar cambios (por defecto es dry-run).'
    )
    parser.add_argument(
        '--dry-run', action='store_true', default=True,
        help='Solo mostrar cambios (default).'
    )
    parser.add_argument(
        '--dias', type=int, default=30,
        help='Días hacia atrás para reportar ventas con variante (default 30).'
    )
    args = parser.parse_args()

    dry_run = not args.apply

    app = create_app(os.environ.get('FLASK_ENV', 'production'))

    print('=' * 70)
    print('  FIX STOCK VARIANTES — Orbita System')
    print(f'  Modo: {"DRY-RUN (no guarda)" if dry_run else "APPLY (guarda cambios)"}')
    print(f'  Fecha: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    print('=' * 70)

    if not dry_run:
        print('\n⚠️  Vas a MODIFICAR la base de datos.')
        print('   ¿Hiciste backup? Si no, cancela con Ctrl+C en 5 segundos...')
        import time
        for i in range(5, 0, -1):
            print(f'   {i}...')
            time.sleep(1)

    with app.app_context():
        try:
            n1 = sincronizar_stock_padres(dry_run=dry_run)
            n2 = reportar_ventas_con_variante(dias=args.dias)
            n3 = reportar_variantes_huerfanas()

            print('\n' + '=' * 70)
            print('  RESUMEN')
            print('=' * 70)
            print(f'  Productos desincronizados:   {n1}')
            print(f'  Ventas con variante:         {n2}')
            print(f'  Variantes huérfanas:         {n3}')

            if dry_run:
                print('\n  ⚠️  No se guardó nada. Ejecuta con --apply para aplicar.')
            else:
                print('\n  ✅ Cambios guardados en la BD.')

            print('=' * 70)

        except Exception as e:
            db.session.rollback()
            print(f'\n❌ ERROR: {e}')
            import traceback
            traceback.print_exc()
            sys.exit(1)


if __name__ == '__main__':
    main()