from dash import Dash, dcc, html, Input, Output, State, callback, dash_table
import dash_bootstrap_components as dbc
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from sqlalchemy import create_engine, text
from datetime import datetime, timedelta
import logging
from flask_caching import Cache
import io

def init_dash_compra_ideal_app(flask_app):
    """Inicializa la aplicación Dash de Compra Ideal"""
    
    # Configuración de Dash
    dash_app = Dash(
        __name__,
        server=flask_app,
        url_base_pathname='/compra_ideal/',
        external_stylesheets=[dbc.themes.BOOTSTRAP, dbc.icons.FONT_AWESOME],
        suppress_callback_exceptions=True
    )
    
    # Configuración de logging
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger(__name__)
    
    # Configuración de caching
    cache = Cache(dash_app.server, config={
        'CACHE_TYPE': 'SimpleCache',
        'CACHE_DEFAULT_TIMEOUT': 300  # 5 minutos
    })
    
    # Conexión a la base de datos
    def get_database_engine():
        try:
            DATABASE_URI = "mssql+pyodbc://sa:S%40na%2As1@26.88.149.22/DB_SANFALIFE_SS?driver=ODBC+Driver+17+for+SQL+Server"
            engine = create_engine(DATABASE_URI)
            # Test connection
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            logger.info("Conexión a BD establecida correctamente")
            return engine
        except Exception as e:
            logger.error(f"Error conectando a la BD: {e}")
            return None

    engine = get_database_engine()

    # FUNCIONES PARA OBTENER DATOS DE SUCURSALES Y ALMACENES
    @cache.memoize(timeout=3600)
    def obtener_sucursales_db():
        """Obtiene la lista de sucursales desde la base de datos"""
        try:
            query = """
            SELECT DISTINCT 
                sc_cve_Sucursal as codigo,
                Sc_Descripcion as nombre
            FROM sucursal
            WHERE sc_cve_Sucursal IS NOT NULL
            ORDER BY sc_cve_Sucursal
            """
            df = ejecutar_consulta_segura(query)
            if not df.empty:
                return [{'label': f"{row['nombre']} - {row['codigo']}", 'value': row['codigo']} 
                        for _, row in df.iterrows()]
            else:
                logger.warning("No se encontraron sucursales en la BD, usando valores por defecto")
                return [{'label': 'Principal - 0001', 'value': '0001'}]
        except Exception as e:
            logger.error(f"Error obteniendo sucursales: {e}")
            return [{'label': 'Principal - 0001', 'value': '0001'}]

    @cache.memoize(timeout=3600)
    def obtener_almacenes_db(sucursal='0001'):
        """Obtiene la lista de almacenes para una sucursal desde la base de datos"""
        try:
            query = """
            SELECT DISTINCT 
                al_cve_Almacen as codigo,
                al_Descripcion as nombre
            FROM almacen
            WHERE sc_cve_Sucursal = :sucursal
                AND al_cve_Almacen IS NOT NULL
            ORDER BY al_cve_Almacen
            """
            df = ejecutar_consulta_segura(query, {'sucursal': sucursal})
            if not df.empty:
                return [{'label': f"{row['nombre']} - {row['codigo']}", 'value': row['codigo']} 
                        for _, row in df.iterrows()]
            else:
                logger.warning(f"No se encontraron almacenes para sucursal {sucursal}, usando valores por defecto")
                return [{'label': 'Almacén Principal - 0001', 'value': '0001'}]
        except Exception as e:
            logger.error(f"Error obteniendo almacenes: {e}")
            return [{'label': 'Almacén Principal - 0001', 'value': '0001'}]

    # FUNCIÓN CORREGIDA: obtener_metricas_principales
    @cache.memoize(timeout=300)
    def obtener_metricas_principales(fecha_inicio, fecha_fin, sucursal='0001', almacen='0001'):
        """Obtiene las métricas principales para las tarjetas - AHORA USA SUCURSAL Y ALMACÉN"""
        try:
            # Productos TOP - CORREGIDO: ahora filtra por sucursal
            query_top = """
            SELECT COUNT(*) as cantidad_productos_top
            FROM (
                SELECT TOP 10 p.Pr_Cve_Producto
                FROM venta v
                JOIN producto p ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
                WHERE v.Es_Cve_Estado <> 'CA'
                AND v.Sc_cve_Sucursal = :sucursal
                AND v.vn_fecha BETWEEN :fecha_inicio AND :fecha_fin
                GROUP BY p.Pr_Cve_Producto
                ORDER BY SUM(v.Vn_Precio_Neto_Importe) DESC
            ) as top_10
            """
            df_top = ejecutar_consulta_segura(query_top, {
                'fecha_inicio': fecha_inicio,
                'fecha_fin': fecha_fin,
                'sucursal': sucursal
            })
            productos_top = df_top['cantidad_productos_top'].iloc[0] if not df_top.empty else 0
            
            # Productos Urgentes - CORREGIDO: ahora usa el almacén seleccionado
            query_urgentes = """
            SELECT COUNT(DISTINCT p.Pr_Cve_Producto) as productos_urgentes
            FROM producto p
            INNER JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto 
                AND e.sc_cve_Sucursal = :sucursal
                AND e.al_cve_Almacen = :almacen
            WHERE e.ex_Cantidad_control_1 < 10
            """
            df_urgentes = ejecutar_consulta_segura(query_urgentes, {
                'sucursal': sucursal,
                'almacen': almacen
            })
            productos_urgentes = df_urgentes['productos_urgentes'].iloc[0] if not df_urgentes.empty else 0
            
            # Productos en Tendencia - MODIFICADO: usa todo el historial disponible
            query_tendencia = """
            WITH ventas_mes AS (
                SELECT 
                    p.Pr_Cve_Producto,
                    MONTH(v.vn_fecha) as mes,
                    YEAR(v.vn_fecha) as año,
                    SUM(v.Vn_Cantidad_Control_1) as cantidad_vendida,
                    LAG(SUM(v.Vn_Cantidad_Control_1), 1) OVER (
                        PARTITION BY p.Pr_Cve_Producto, v.Sc_cve_Sucursal 
                        ORDER BY YEAR(v.vn_fecha), MONTH(v.vn_fecha)
                    ) as cantidad_mes_anterior
                FROM venta v
                JOIN producto p ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
                WHERE v.Es_Cve_Estado <> 'CA'
                AND v.Sc_cve_Sucursal = :sucursal
                GROUP BY p.Pr_Cve_Producto, YEAR(v.vn_fecha), MONTH(v.vn_fecha), v.Sc_cve_Sucursal
            ),
            crecimiento AS (
                SELECT 
                    Pr_Cve_Producto,
                    AVG(
                        CASE 
                            WHEN cantidad_mes_anterior > 0 
                            THEN (cantidad_vendida - cantidad_mes_anterior) * 100.0 / cantidad_mes_anterior
                            ELSE 0 
                        END
                    ) as tasa_crecimiento
                FROM ventas_mes
                WHERE cantidad_mes_anterior IS NOT NULL
                GROUP BY Pr_Cve_Producto
            )
            SELECT COUNT(*) as productos_tendencia
            FROM crecimiento
            WHERE tasa_crecimiento > 10
            """
            df_tendencia = ejecutar_consulta_segura(query_tendencia, {
                'sucursal': sucursal
            })
            productos_tendencia = df_tendencia['productos_tendencia'].iloc[0] if not df_tendencia.empty else 0
            
            # Porcentaje de Inventario OK - CORREGIDO: ahora usa el almacén seleccionado
            query_inventario_ok = """
            SELECT 
                CASE 
                    WHEN COUNT(*) > 0 THEN 
                        ROUND(
                            CAST(SUM(CASE WHEN e.ex_Cantidad_control_1 >= 20 THEN 1 ELSE 0 END) AS FLOAT) * 100.0 / 
                            COUNT(*), 
                            0
                        )
                    ELSE 0 
                END as porcentaje_inventario_ok
            FROM producto p
            INNER JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto 
                AND e.sc_cve_Sucursal = :sucursal
                AND e.al_cve_Almacen = :almacen
            """
            df_inventario_ok = ejecutar_consulta_segura(query_inventario_ok, {
                'sucursal': sucursal,
                'almacen': almacen
            })
            porcentaje_inventario_ok = df_inventario_ok['porcentaje_inventario_ok'].iloc[0] if not df_inventario_ok.empty else 0
            
            return {
                'productos_top': int(productos_top),
                'productos_urgentes': int(productos_urgentes),
                'productos_tendencia': int(productos_tendencia),
                'porcentaje_inventario_ok': int(porcentaje_inventario_ok)
            }
            
        except Exception as e:
            logger.error(f"Error obteniendo métricas principales: {e}")
            return {
                'productos_top': 0,
                'productos_urgentes': 0,
                'productos_tendencia': 0,
                'porcentaje_inventario_ok': 0
            }
    
    # Consultas SQL parametrizadas
    def ejecutar_consulta_segura(query, params=None):
        """Ejecuta consultas SQL de manera segura con parámetros"""
        try:
            if engine is None:
                raise Exception("Motor de BD no disponible")
            
            with engine.connect() as conn:
                result = pd.read_sql(text(query), conn, params=params)
            return result
        except Exception as e:
            logger.error(f"Error en consulta SQL: {e}")
            return pd.DataFrame()

    # FUNCIÓN CORREGIDA: obtener_productos_top
    @cache.memoize(timeout=300)
    def obtener_productos_top(fecha_inicio, fecha_fin, sucursal='0001', almacen='0001'):
        """Top productos por ventas - AHORA USA SUCURSAL Y ALMACÉN"""
        query = """
        SELECT 
            p.Pr_Cve_Producto,
            p.Pr_Descripcion,
            p.Pr_Barras,
            ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) as cantidad_vendida,
            ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) as ventas_totales,
            ISNULL(SUM(v.Vn_Precio_Neto_Importe) - SUM(v.Vn_Costo_Importe), 0) as utilidad_bruta,
            ISNULL(e.ex_Cantidad_control_1, 0) as existencia,
            CASE 
                WHEN ISNULL(e.ex_Cantidad_control_1, 0) < 10 THEN 'COMPRAR URGENTE'
                WHEN ISNULL(e.ex_Cantidad_control_1, 0) < 20 THEN 'COMPRAR PRONTO'
                ELSE 'INVENTARIO OK'
            END as recomendacion,
            CASE 
                WHEN ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) > 0 
                THEN ROUND(
                    (ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) - ISNULL(SUM(v.Vn_Costo_Importe), 0)) * 100.0 / 
                    NULLIF(ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0), 0), 
                    2
                )
                ELSE 0 
            END as margen_porcentaje
        FROM producto p
        LEFT JOIN venta v ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            AND v.Es_Cve_Estado <> 'CA'
            AND v.Sc_cve_Sucursal = :sucursal
            AND v.vn_fecha BETWEEN :fecha_inicio AND :fecha_fin
        LEFT JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto 
            AND e.sc_cve_Sucursal = :sucursal
            AND e.al_cve_Almacen = :almacen
        GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion, p.Pr_Barras, e.ex_Cantidad_control_1
        HAVING ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) > 0
        ORDER BY ventas_totales DESC
        """
        return ejecutar_consulta_segura(query, {
            'fecha_inicio': fecha_inicio,
            'fecha_fin': fecha_fin,
            'sucursal': sucursal,
            'almacen': almacen
        })

    # FUNCIÓN MODIFICADA: obtener_productos_tendencia - AHORA USA TODO EL HISTORIAL
    @cache.memoize(timeout=300)
    def obtener_productos_tendencia(sucursal='0001'):
        """Productos en tendencia - AHORA USA TODO EL HISTORIAL DE VENTAS"""
        query = """
        WITH ventas_mes AS (
            SELECT 
                p.Pr_Cve_Producto,
                p.Pr_Descripcion,
                YEAR(v.vn_fecha) as año,
                MONTH(v.vn_fecha) as mes,
                SUM(v.Vn_Cantidad_Control_1) as cantidad_vendida,
                LAG(SUM(v.Vn_Cantidad_Control_1), 1) OVER (
                    PARTITION BY p.Pr_Cve_Producto, v.Sc_cve_Sucursal 
                    ORDER BY YEAR(v.vn_fecha), MONTH(v.vn_fecha)
                ) as cantidad_mes_anterior
            FROM venta v
            JOIN producto p ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            WHERE v.Es_Cve_Estado <> 'CA'
            AND v.Sc_cve_Sucursal = :sucursal
            GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion, YEAR(v.vn_fecha), MONTH(v.vn_fecha), v.Sc_cve_Sucursal
        )
        SELECT 
            Pr_Cve_Producto,
            Pr_Descripcion,
            AVG(
                CASE 
                    WHEN cantidad_mes_anterior > 0 
                    THEN (cantidad_vendida - cantidad_mes_anterior) * 100.0 / cantidad_mes_anterior
                    ELSE 0 
                END
            ) as tasa_crecimiento,
            SUM(cantidad_vendida) as total_vendido
        FROM ventas_mes
        WHERE cantidad_mes_anterior IS NOT NULL
        GROUP BY Pr_Cve_Producto, Pr_Descripcion
        HAVING AVG(
            CASE 
                WHEN cantidad_mes_anterior > 0 
                THEN (cantidad_vendida - cantidad_mes_anterior) * 100.0 / cantidad_mes_anterior
                ELSE 0 
            END
        ) > 10
        ORDER BY tasa_crecimiento DESC
        """
        return ejecutar_consulta_segura(query, {
            'sucursal': sucursal
        })

    # FUNCIÓN CORREGIDA: obtener_recomendacion_compra - AHORA LIMITADO A 100 REGISTROS
    @cache.memoize(timeout=300)
    def obtener_recomendacion_compra(fecha_inicio, fecha_fin, sucursal='0001', almacen='0001'):
        """Recomendaciones de compra - AHORA USA SUCURSAL Y ALMACÉN Y LIMITADO A TOP 100"""
        query = """
        SELECT TOP 100
            p.pr_barras, 
            p.Pr_Cve_Producto, 
            p.Pr_Descripcion,
            ISNULL(e.ex_Cantidad_control_1, 0) as existencia_actual,
            ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) as ventas_periodo,
            CASE 
                WHEN ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) > 0 
                THEN ROUND(
                    CAST(ISNULL(e.ex_Cantidad_control_1, 0) AS FLOAT) / 
                    NULLIF(
                        CAST(ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) AS FLOAT) / 
                        NULLIF(DATEDIFF(DAY, :fecha_inicio, :fecha_fin) + 1, 0), 
                        0
                    ), 
                    1
                )
                ELSE NULL 
            END as dias_inventario,
            CASE
                WHEN ISNULL(e.ex_Cantidad_control_1, 0) < 10 THEN 'COMPRAR URGENTE'
                WHEN ISNULL(e.ex_Cantidad_control_1, 0) < 20 THEN 'COMPRAR PRONTO'
                ELSE 'INVENTARIO OK'
            END as recomendacion,
            ROUND(ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0), 2) as ventas_monetarias
        FROM producto p
        LEFT JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto 
            AND e.sc_cve_Sucursal = :sucursal
            AND e.al_cve_Almacen = :almacen
        LEFT JOIN venta v ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            AND v.Es_Cve_Estado <> 'CA'
            AND v.Sc_cve_Sucursal = :sucursal
            AND v.vn_fecha BETWEEN :fecha_inicio AND :fecha_fin
        WHERE p.pr_barras NOT LIKE '%_PCC%' and p.pr_barras NOT LIKE '%_1%'
        GROUP BY p.pr_barras, p.Pr_Cve_Producto, p.Pr_Descripcion, e.ex_Cantidad_control_1
        HAVING ISNULL(e.ex_Cantidad_control_1, 0) > 0
        ORDER BY 
            CASE 
                WHEN ISNULL(e.ex_Cantidad_control_1, 0) < 10 THEN 1
                WHEN ISNULL(e.ex_Cantidad_control_1, 0) < 20 THEN 2
                ELSE 3
            END,
            dias_inventario ASC
        """
        return ejecutar_consulta_segura(query, {
            'fecha_inicio': fecha_inicio,
            'fecha_fin': fecha_fin,
            'sucursal': sucursal,
            'almacen': almacen
        })

    # FUNCIÓN CORREGIDA: analisis_abc
    @cache.memoize(timeout=300)
    def analisis_abc(fecha_inicio, fecha_fin, sucursal='0001'):
        """Análisis ABC - AHORA FILTRA POR SUCURSAL"""
        query = """
        WITH ventas_producto AS (
            SELECT 
                p.Pr_Cve_Producto,
                p.Pr_Descripcion,
                SUM(v.Vn_Precio_Neto_Importe) as ventas_totales,
                SUM(v.Vn_Cantidad_Control_1) as cantidad_vendida,
                ISNULL(SUM(v.Vn_Precio_Neto_Importe) - SUM(v.Vn_Costo_Importe), 0) as utilidad_bruta
            FROM venta v
            JOIN producto p ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            WHERE v.Es_Cve_Estado <> 'CA'
            AND v.Sc_cve_Sucursal = :sucursal
            AND v.vn_fecha BETWEEN :fecha_inicio AND :fecha_fin
            GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion
        ),
        total_ventas AS (
            SELECT SUM(ventas_totales) as total FROM ventas_producto
        )
        SELECT 
            vp.*,
            vp.ventas_totales / tv.total as porcentaje_total,
            SUM(vp.ventas_totales / tv.total) OVER (ORDER BY vp.ventas_totales DESC) as porcentaje_acumulado,
            CASE
                WHEN SUM(vp.ventas_totales / tv.total) OVER (ORDER BY vp.ventas_totales DESC) <= 0.8 THEN 'A'
                WHEN SUM(vp.ventas_totales / tv.total) OVER (ORDER BY vp.ventas_totales DESC) <= 0.95 THEN 'B'
                ELSE 'C'
            END as categoria_abc
        FROM ventas_producto vp, total_ventas tv
        ORDER BY vp.ventas_totales DESC
        """
        return ejecutar_consulta_segura(query, {
            'fecha_inicio': fecha_inicio,
            'fecha_fin': fecha_fin,
            'sucursal': sucursal
        })

    # FUNCIÓN CORREGIDA: obtener_estacionalidad - AHORA CON LOG MEJORADO
    @cache.memoize(timeout=300)
    def obtener_estacionalidad(fecha_inicio, fecha_fin, sucursal='0001'):
        """Análisis de estacionalidad - AHORA FILTRA POR SUCURSAL Y CON MEJORAS"""
        try:
            query = """
            SELECT 
                MONTH(v.vn_fecha) as mes,
                DATENAME(MONTH, v.vn_fecha) as nombre_mes,
                SUM(v.Vn_Cantidad_Control_1) as cantidad_vendida,
                SUM(v.Vn_Precio_Neto_Importe) as ventas_totales,
                COUNT(DISTINCT v.Pr_Cve_Producto) as productos_vendidos,
                AVG(v.Vn_Precio_Neto_Importe) as ticket_promedio
            FROM venta v
            WHERE v.Es_Cve_Estado <> 'CA'
            AND v.Sc_cve_Sucursal = :sucursal
            AND v.vn_fecha BETWEEN :fecha_inicio AND :fecha_fin
            GROUP BY MONTH(v.vn_fecha), DATENAME(MONTH, v.vn_fecha)
            ORDER BY mes
            """
            df = ejecutar_consulta_segura(query, {
                'fecha_inicio': fecha_inicio,
                'fecha_fin': fecha_fin,
                'sucursal': sucursal
            })
            
            if df.empty:
                logger.warning(f"No se encontraron datos de estacionalidad para sucursal {sucursal} en el período {fecha_inicio} a {fecha_fin}")
            
            return df
        except Exception as e:
            logger.error(f"Error en obtener_estacionalidad: {e}")
            return pd.DataFrame()

    # FUNCIÓN CORREGIDA: obtener_dias_inventario
    @cache.memoize(timeout=300)
    def obtener_dias_inventario(fecha_inicio, fecha_fin, sucursal='0001', almacen='0001'):
        """Días de inventario - AHORA USA SUCURSAL Y ALMACÉN"""
        try:
            query = """
            SELECT TOP 20
                p.Pr_Cve_Producto,
                p.Pr_Descripcion,
                ISNULL(e.ex_Cantidad_control_1, 0) as existencia_actual,
                ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) as ventas_periodo,
                CASE 
                    WHEN ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) > 0 
                    THEN ROUND(
                        CAST(ISNULL(e.ex_Cantidad_control_1, 0) AS FLOAT) * 
                        NULLIF(DATEDIFF(DAY, :fecha_inicio, :fecha_fin) + 1, 0) / 
                        CAST(ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) AS FLOAT), 
                        1
                    )
                    ELSE NULL 
                END as dias_inventario,
                ROUND(ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0), 2) as ventas_totales,
                ROUND(
                    CASE 
                        WHEN ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) > 0 
                        THEN (ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) - ISNULL(SUM(v.Vn_Costo_Importe), 0)) * 100.0 / 
                             SUM(v.Vn_Precio_Neto_Importe)
                        ELSE 0 
                    END, 
                    2
                ) as margen_porcentaje
            FROM producto p
            LEFT JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto 
                AND e.sc_cve_Sucursal = :sucursal
                AND e.al_cve_Almacen = :almacen
            LEFT JOIN venta v ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
                AND v.Es_Cve_Estado <> 'CA'
                AND v.Sc_cve_Sucursal = :sucursal
                AND v.vn_fecha BETWEEN :fecha_inicio AND :fecha_fin
            WHERE p.pr_barras NOT LIKE '%_PCC%' 
                AND p.pr_barras NOT LIKE '%_1%'
            GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion, e.ex_Cantidad_control_1
            HAVING ISNULL(e.ex_Cantidad_control_1, 0) > 0
                AND ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) > 0
            ORDER BY dias_inventario ASC
            """
            return ejecutar_consulta_segura(query, {
                'fecha_inicio': fecha_inicio,
                'fecha_fin': fecha_fin,
                'sucursal': sucursal,
                'almacen': almacen
            })
        except Exception as e:
            logger.error(f"Error en obtener_dias_inventario: {e}")
            return pd.DataFrame()

    # NUEVA FUNCIÓN: obtener_productos_sin_movimiento
    @cache.memoize(timeout=300)
    def obtener_productos_sin_movimiento(sucursal='0001', almacen='0001'):
        """Productos sin movimiento en diferentes rangos de días"""
        try:
            hoy = datetime.now()
            fecha_365 = hoy - timedelta(days=365)
            fecha_90 = hoy - timedelta(days=90)
            fecha_60 = hoy - timedelta(days=60)
            fecha_30 = hoy - timedelta(days=30)
            
            query = """
            SELECT 
                p.Pr_Cve_Producto,
                p.Pr_Descripcion,
                p.Pr_Barras,
                ISNULL(e.ex_Cantidad_control_1, 0) as existencia_actual,
                ISNULL(e.ex_Costo_Promedio, 0) as costo_promedio,
                ISNULL(e.ex_Cantidad_control_1 * e.ex_Costo_Promedio, 0) as valor_inventario,
                (
                    SELECT COUNT(*) 
                    FROM venta v 
                    WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                        AND v.Sc_cve_Sucursal = :sucursal
                        AND v.vn_fecha >= :fecha_30
                        AND v.Es_Cve_Estado <> 'CA'
                ) as ventas_30d,
                (
                    SELECT COUNT(*) 
                    FROM venta v 
                    WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                        AND v.Sc_cve_Sucursal = :sucursal
                        AND v.vn_fecha >= :fecha_60
                        AND v.Es_Cve_Estado <> 'CA'
                ) as ventas_60d,
                (
                    SELECT COUNT(*) 
                    FROM venta v 
                    WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                        AND v.Sc_cve_Sucursal = :sucursal
                        AND v.vn_fecha >= :fecha_90
                        AND v.Es_Cve_Estado <> 'CA'
                ) as ventas_90d,
                (
                    SELECT COUNT(*) 
                    FROM venta v 
                    WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                        AND v.Sc_cve_Sucursal = :sucursal
                        AND v.vn_fecha >= :fecha_365
                        AND v.Es_Cve_Estado <> 'CA'
                ) as ventas_365d,
                CASE
                    WHEN (
                        SELECT COUNT(*) 
                        FROM venta v 
                        WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                            AND v.Sc_cve_Sucursal = :sucursal
                            AND v.vn_fecha >= :fecha_30
                            AND v.Es_Cve_Estado <> 'CA'
                    ) = 0 THEN 'SIN MOVIMIENTO 30D'
                    WHEN (
                        SELECT COUNT(*) 
                        FROM venta v 
                        WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                            AND v.Sc_cve_Sucursal = :sucursal
                            AND v.vn_fecha >= :fecha_60
                            AND v.Es_Cve_Estado <> 'CA'
                    ) = 0 THEN 'SIN MOVIMIENTO 60D'
                    WHEN (
                        SELECT COUNT(*) 
                        FROM venta v 
                        WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                            AND v.Sc_cve_Sucursal = :sucursal
                            AND v.vn_fecha >= :fecha_90
                            AND v.Es_Cve_Estado <> 'CA'
                    ) = 0 THEN 'SIN MOVIMIENTO 90D'
                    WHEN (
                        SELECT COUNT(*) 
                        FROM venta v 
                        WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                            AND v.Sc_cve_Sucursal = :sucursal
                            AND v.vn_fecha >= :fecha_365
                            AND v.Es_Cve_Estado <> 'CA'
                    ) = 0 THEN 'SIN MOVIMIENTO 365D'
                    ELSE 'CON MOVIMIENTO'
                END as categoria_movimiento,
                (
                    SELECT MAX(vn_fecha) 
                    FROM venta v 
                    WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                        AND v.Sc_cve_Sucursal = :sucursal
                        AND v.Es_Cve_Estado <> 'CA'
                ) as ultima_venta
            FROM producto p
            LEFT JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto 
                AND e.sc_cve_Sucursal = :sucursal
                AND e.al_cve_Almacen = :almacen
            WHERE p.pr_barras NOT LIKE '%_PCC%' 
                AND p.pr_barras NOT LIKE '%_1%'
                AND ISNULL(e.ex_Cantidad_control_1, 0) > 0
            ORDER BY 
                CASE 
                    WHEN (
                        SELECT COUNT(*) 
                        FROM venta v 
                        WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                            AND v.Sc_cve_Sucursal = :sucursal
                            AND v.vn_fecha >= :fecha_30
                            AND v.Es_Cve_Estado <> 'CA'
                    ) = 0 THEN 1
                    WHEN (
                        SELECT COUNT(*) 
                        FROM venta v 
                        WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                            AND v.Sc_cve_Sucursal = :sucursal
                            AND v.vn_fecha >= :fecha_60
                            AND v.Es_Cve_Estado <> 'CA'
                    ) = 0 THEN 2
                    WHEN (
                        SELECT COUNT(*) 
                        FROM venta v 
                        WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                            AND v.Sc_cve_Sucursal = :sucursal
                            AND v.vn_fecha >= :fecha_90
                            AND v.Es_Cve_Estado <> 'CA'
                    ) = 0 THEN 3
                    WHEN (
                        SELECT COUNT(*) 
                        FROM venta v 
                        WHERE v.Pr_Cve_Producto = p.Pr_Cve_Producto 
                            AND v.Sc_cve_Sucursal = :sucursal
                            AND v.vn_fecha >= :fecha_365
                            AND v.Es_Cve_Estado <> 'CA'
                    ) = 0 THEN 4
                    ELSE 5
                END,
                valor_inventario DESC
            """
            return ejecutar_consulta_segura(query, {
                'sucursal': sucursal,
                'almacen': almacen,
                'fecha_30': fecha_30,
                'fecha_60': fecha_60,
                'fecha_90': fecha_90,
                'fecha_365': fecha_365
            })
        except Exception as e:
            logger.error(f"Error en obtener_productos_sin_movimiento: {e}")
            return pd.DataFrame()

    # FUNCIÓN CORREGIDA: obtener_top_margenes
    @cache.memoize(timeout=300)
    def obtener_top_margenes(fecha_inicio, fecha_fin, sucursal='0001', almacen='0001'):
        """Top productos por margen - AHORA USA SUCURSAL Y ALMACÉN"""
        try:
            query = """
            SELECT TOP 15
                p.Pr_Cve_Producto,
                p.Pr_Descripcion,
                ISNULL(e.ex_Cantidad_control_1, 0) as existencia,
                ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) as ventas_totales,
                ISNULL(SUM(v.Vn_Precio_Neto_Importe) - SUM(v.Vn_Costo_Importe), 0) as utilidad_bruta,
                CASE 
                    WHEN ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) > 0 
                    THEN ROUND(
                        (ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) - ISNULL(SUM(v.Vn_Costo_Importe), 0)) * 100.0 / 
                        SUM(v.Vn_Precio_Neto_Importe), 
                        2
                    )
                    ELSE 0 
                END as margen_porcentaje
            FROM venta v
            JOIN producto p ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            LEFT JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto 
                AND e.sc_cve_Sucursal = :sucursal
                AND e.al_cve_Almacen = :almacen
            WHERE v.Es_Cve_Estado <> 'CA'
                AND v.Sc_cve_Sucursal = :sucursal
                AND v.vn_fecha BETWEEN :fecha_inicio AND :fecha_fin
                AND v.Vn_Precio_Neto_Importe > 0
                AND v.Vn_Costo_Importe > 0
            GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion, e.ex_Cantidad_control_1
            HAVING ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) > 0
                AND (ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) - ISNULL(SUM(v.Vn_Costo_Importe), 0)) > 0
            ORDER BY margen_porcentaje DESC
            """
            return ejecutar_consulta_segura(query, {
                'fecha_inicio': fecha_inicio,
                'fecha_fin': fecha_fin,
                'sucursal': sucursal,
                'almacen': almacen
            })
        except Exception as e:
            logger.error(f"Error en obtener_top_margenes: {e}")
            return pd.DataFrame()

    # Función para generar archivos Excel
    def generar_excel_desde_dataframe(df, nombre_archivo):
        """Genera un archivo Excel a partir de un DataFrame"""
        if df.empty:
            return None
            
        output = io.BytesIO()
        
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, sheet_name='Datos', index=False)
            
            worksheet = writer.sheets['Datos']
            for column in worksheet.columns:
                max_length = 0
                column_letter = column[0].column_letter
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width
            
            metadata_df = pd.DataFrame({
                'Parámetro': ['Fecha Generación', 'Total Registros', 'Tipo de Datos'],
                'Valor': [
                    datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    len(df),
                    'Datos del Gráfico'
                ]
            })
            metadata_df.to_excel(writer, sheet_name='Metadatos', index=False)
        
        excel_data = output.getvalue()
        
        return dcc.send_bytes(
            excel_data,
            filename=nombre_archivo
        )

    # Layout del Dashboard
    dash_app.layout = dbc.Container([
        # Header con métricas principales
        html.Div([
            dbc.Row([
                dbc.Col(html.H1("🏥 Dashboard de Compra Ideal - Farmacia Sanfalife", 
                               className="text-primary mb-4"), width=12)
            ]),
            
            # Tarjetas de métricas rápidas
            dbc.Row([
                dbc.Col(dbc.Card([
                    dbc.CardBody([
                        html.Div([
                            html.Div([
                                html.H4("Productos TOP", className="card-title mb-0"),
                                html.H3(id="card-top-value", className="mt-2 mb-1"),
                                html.Small(id="card-top-delta", className="text-success")
                            ], className="flex-grow-1"),
                            html.Div(
                                html.I(className="fas fa-star fa-2x text-muted"),
                                className="align-self-center"
                            )
                        ], className="d-flex justify-content-between")
                    ])
                ], className="shadow-sm border-0"), md=3),
                
                dbc.Col(dbc.Card([
                    dbc.CardBody([
                        html.Div([
                            html.Div([
                                html.H4("Urgentes", className="card-title mb-0"),
                                html.H3(id="card-urgentes-value", className="mt-2 mb-1"),
                                html.Small(id="card-urgentes-delta", className="text-danger")
                            ], className="flex-grow-1"),
                            html.Div(
                                html.I(className="fas fa-exclamation-triangle fa-2x text-muted"),
                                className="align-self-center"
                            )
                        ], className="d-flex justify-content-between")
                    ])
                ], className="shadow-sm border-0"), md=3),
                
                dbc.Col(dbc.Card([
                    dbc.CardBody([
                        html.Div([
                            html.Div([
                                html.H4("Tendencia +", className="card-title mb-0"),
                                html.H3(id="card-tendencia-value", className="mt-2 mb-1"),
                                html.Small(id="card-tendencia-delta", className="text-success")
                            ], className="flex-grow-1"),
                            html.Div(
                                html.I(className="fas fa-chart-line fa-2x text-muted"),
                                className="align-self-center"
                            )
                        ], className="d-flex justify-content-between")
                    ])
                ], className="shadow-sm border-0"), md=3),
                
                dbc.Col(dbc.Card([
                    dbc.CardBody([
                        html.Div([
                            html.Div([
                                html.H4("Inventario OK", className="card-title mb-0"),
                                html.H3(id="card-inventario-value", className="mt-2 mb-1"),
                                html.Small(id="card-inventario-delta", className="text-info")
                            ], className="flex-grow-1"),
                            html.Div(
                                html.I(className="fas fa-check-circle fa-2x text-muted"),
                                className="align-self-center"
                            )
                        ], className="d-flex justify-content-between")
                    ])
                ], className="shadow-sm border-0"), md=3),
            ], className="mb-4")
        ]),
        
        # Filtros
        dbc.Card([
            dbc.CardBody([
                dbc.Row([
                    dbc.Col([
                        html.Label("🏪 Sucursal:", className="font-weight-bold"),
                        dcc.Dropdown(
                            id='sucursal-dropdown',
                            options=obtener_sucursales_db(),
                            value='0001',
                            clearable=False
                        )
                    ], md=3),
                    
                    dbc.Col([
                        html.Label("📦 Almacén:", className="font-weight-bold"),
                        dcc.Dropdown(
                            id='almacen-dropdown',
                            options=obtener_almacenes_db('0001'),
                            value='0001',
                            clearable=False
                        )
                    ], md=2),
                    
                    dbc.Col([
                        html.Label("📅 Rango de Fechas:", className="font-weight-bold"),
                        dcc.DatePickerRange(
                            id='date-range',
                            min_date_allowed=datetime(2023, 1, 1),
                            max_date_allowed=datetime(2025, 12, 31),
                            start_date=datetime(2024, 1, 1),
                            end_date=datetime(2024, 12, 31),
                            display_format='YYYY-MM-DD'
                        )
                    ], md=5),
                    
                    dbc.Col([
                        html.Label("🔍 Filtro Rápido:", className="font-weight-bold"),
                        dcc.Dropdown(
                            id='filtro-rapido',
                            options=[
                                {'label': 'Últimos 30 días', 'value': '30d'},
                                {'label': 'Últimos 90 días', 'value': '90d'},
                                {'label': 'Año Actual', 'value': 'ytd'},
                                {'label': 'Año Anterior', 'value': 'last_year'}
                            ],
                            placeholder="Seleccionar período..."
                        )
                    ], md=2)
                ])
            ])
        ], className="mb-4 shadow"),
        
        # Elementos de descarga
        dcc.Download(id="download-top-ventas"),
        dcc.Download(id="download-top-rentabilidad"),
        dcc.Download(id="download-tendencia-crecimiento"),
        dcc.Download(id="download-abc"),
        dcc.Download(id="download-estacionalidad"),
        dcc.Download(id="download-inventario-ventas"),
        dcc.Download(id="download-dias-inventario"),
        dcc.Download(id="download-top-margen"),
        
        # Pestañas principales
        dcc.Tabs(id="main-tabs", value='tab-overview', children=[
            # Pestaña 1: Vista General
            dcc.Tab(label='📊 Vista General', value='tab-overview', children=[
                dbc.Row([
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.Div([
                                    html.H5("📈 Top 10 Productos por Ventas", className="mb-0"),
                                    dbc.Button(
                                        [html.I(className="fas fa-file-excel me-1"), "Descargar"],
                                        id="btn-download-top-ventas",
                                        color="success",
                                        size="sm",
                                        className="float-end"
                                    )
                                ], className="d-flex justify-content-between align-items-center")
                            ]),
                            dbc.CardBody(dcc.Graph(id='top-ventas-chart'))
                        ], className="shadow-sm mb-4")
                    ], md=6),
                    
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.Div([
                                    html.H5("💰 Top 10 por Rentabilidad", className="mb-0"),
                                    dbc.Button(
                                        [html.I(className="fas fa-file-excel me-1"), "Descargar"],
                                        id="btn-download-top-rentabilidad",
                                        color="success",
                                        size="sm",
                                        className="float-end"
                                    )
                                ], className="d-flex justify-content-between align-items-center")
                            ]),
                            dbc.CardBody(dcc.Graph(id='top-rentabilidad-chart'))
                        ], className="shadow-sm mb-4")
                    ], md=6)
                ]),
                
                dbc.Row([
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.H5("🚨 Recomendaciones de Compra Urgente (Top 100)", className="mb-0"),
                                html.Small("Productos que requieren atención prioritaria", className="text-muted")
                            ]),
                            dbc.CardBody([
                                dbc.Alert("Se han identificado productos con inventario crítico", 
                                         color="warning", className="mb-3"),
                                html.Div(id='recomendacion-compra-table')
                            ])
                        ], className="shadow-sm")
                    ], md=12)
                ])
            ]),
            
            # Pestaña 2: Tendencias & ABC
            dcc.Tab(label='📈 Tendencias & ABC', value='tab-tendencias', children=[
                dbc.Row([
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.Div([
                                    html.H5("🚀 Productos con Mayor Crecimiento (Historial Completo)", className="mb-0"),
                                    dbc.Button(
                                        [html.I(className="fas fa-file-excel me-1"), "Descargar"],
                                        id="btn-download-tendencia-crecimiento",
                                        color="success",
                                        size="sm",
                                        className="float-end"
                                    )
                                ], className="d-flex justify-content-between align-items-center")
                            ]),
                            dbc.CardBody(dcc.Graph(id='tendencia-crecimiento-chart'))
                        ], className="shadow-sm mb-4")
                    ], md=6),
                    
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.Div([
                                    html.H5("🏆 Análisis ABC de Productos", className="mb-0"),
                                    dbc.Button(
                                        [html.I(className="fas fa-file-excel me-1"), "Descargar"],
                                        id="btn-download-abc",
                                        color="success",
                                        size="sm",
                                        className="float-end"
                                    )
                                ], className="d-flex justify-content-between align-items-center")
                            ]),
                            dbc.CardBody(dcc.Graph(id='abc-chart'))
                        ], className="shadow-sm mb-4")
                    ], md=6)
                ]),
                
                dbc.Row([
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.Div([
                                    html.H5("📅 Estacionalidad por Mes", className="mb-0"),
                                    dbc.Button(
                                        [html.I(className="fas fa-file-excel me-1"), "Descargar"],
                                        id="btn-download-estacionalidad",
                                        color="success",
                                        size="sm",
                                        className="float-end"
                                    )
                                ], className="d-flex justify-content-between align-items-center")
                            ]),
                            dbc.CardBody(dcc.Graph(id='estacionalidad-chart'))
                        ], className="shadow-sm")
                    ], md=12)
                ])
            ]),
            
            # Pestaña 3: Inventario Avanzado
            dcc.Tab(label='📦 Inventario Avanzado', value='tab-inventario', children=[
                dbc.Row([
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.Div([
                                    html.H5("📊 Relación Ventas vs. Inventario", className="mb-0"),
                                    dbc.Button(
                                        [html.I(className="fas fa-file-excel me-1"), "Descargar"],
                                        id="btn-download-inventario-ventas",
                                        color="success",
                                        size="sm",
                                        className="float-end"
                                    )
                                ], className="d-flex justify-content-between align-items-center")
                            ]),
                            dbc.CardBody(dcc.Graph(id='inventario-ventas-chart'))
                        ], className="shadow-sm mb-4")
                    ], md=6),
                    
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.Div([
                                    html.H5("⏱️ Días de Inventario Disponible", className="mb-0"),
                                    dbc.Button(
                                        [html.I(className="fas fa-file-excel me-1"), "Descargar"],
                                        id="btn-download-dias-inventario",
                                        color="success",
                                        size="sm",
                                        className="float-end"
                                    )
                                ], className="d-flex justify-content-between align-items-center")
                            ]),
                            dbc.CardBody(dcc.Graph(id='dias-inventario-chart'))
                        ], className="shadow-sm mb-4")
                    ], md=6)
                ]),
                
                dbc.Row([
                    dbc.Col([
                        dbc.Card([
                            dbc.CardHeader([
                                html.H5("🕒 Productos Sin Movimiento por Período", className="mb-0"),
                                html.Small("Inventario sin ventas en diferentes rangos de tiempo", className="text-muted")
                            ]),
                            dbc.CardBody(html.Div(id='sin-movimiento-table'))
                        ], className="shadow-sm")
                    ], md=12)
                ])
            ])
        ]),
        
        # Footer
        html.Footer([
            html.Hr(),
            html.Div([
                html.Small([
                    "🔄 Última actualización: ",
                    html.Span(id="last-update", children=datetime.now().strftime("%Y-%d-%m %H:%M:%S")),
                    " | 📊 Dashboard v2.0 - Sistema de Compra Ideal"
                ], className="text-muted")
            ], className="text-center")
        ], className="mt-4")
    ], fluid=True, className="px-4")

    # Callbacks
    @dash_app.callback(
        [Output('date-range', 'start_date'),
         Output('date-range', 'end_date')],
        [Input('filtro-rapido', 'value')]
    )
    def update_date_range(filtro_rapido):
        hoy = datetime.now()
        
        if filtro_rapido == '30d':
            return hoy - timedelta(days=30), hoy
        elif filtro_rapido == '90d':
            return hoy - timedelta(days=90), hoy
        elif filtro_rapido == 'ytd':
            return datetime(hoy.year, 1, 1), hoy
        elif filtro_rapido == 'last_year':
            return datetime(hoy.year-1, 1, 1), datetime(hoy.year-1, 12, 31)
        
        return datetime(2024, 1, 1), datetime(2024, 12, 31)

    @dash_app.callback(
        Output('almacen-dropdown', 'options'),
        [Input('sucursal-dropdown', 'value')]
    )
    def update_almacenes(sucursal):
        return obtener_almacenes_db(sucursal)

    # Callbacks de descarga
    @dash_app.callback(
        Output('download-top-ventas', 'data'),
        [Input('btn-download-top-ventas', 'n_clicks')],
        [State('date-range', 'start_date'),
         State('date-range', 'end_date'),
         State('sucursal-dropdown', 'value'),
         State('almacen-dropdown', 'value')],
        prevent_initial_call=True
    )
    def download_top_ventas(n_clicks, start_date, end_date, sucursal, almacen):
        if n_clicks:
            df = obtener_productos_top(start_date, end_date, sucursal, almacen).head(10)
            if not df.empty:
                return generar_excel_desde_dataframe(df, f"top_ventas_{sucursal}_{almacen}_{start_date}_a_{end_date}.xlsx")
        return None

    @dash_app.callback(
        Output('download-top-rentabilidad', 'data'),
        [Input('btn-download-top-rentabilidad', 'n_clicks')],
        [State('date-range', 'start_date'),
         State('date-range', 'end_date'),
         State('sucursal-dropdown', 'value'),
         State('almacen-dropdown', 'value')],
        prevent_initial_call=True
    )
    def download_top_rentabilidad(n_clicks, start_date, end_date, sucursal, almacen):
        if n_clicks:
            df = obtener_productos_top(start_date, end_date, sucursal, almacen)
            df = df[df['utilidad_bruta'] > 0].nlargest(10, 'utilidad_bruta')
            if not df.empty:
                return generar_excel_desde_dataframe(df, f"top_rentabilidad_{sucursal}_{almacen}_{start_date}_a_{end_date}.xlsx")
        return None

    @dash_app.callback(
        Output('download-tendencia-crecimiento', 'data'),
        [Input('btn-download-tendencia-crecimiento', 'n_clicks')],
        [State('sucursal-dropdown', 'value')],
        prevent_initial_call=True
    )
    def download_tendencia_crecimiento(n_clicks, sucursal):
        if n_clicks:
            df = obtener_productos_tendencia(sucursal).head(15)
            if not df.empty:
                return generar_excel_desde_dataframe(df, f"tendencia_crecimiento_{sucursal}_historial_completo.xlsx")
        return None

    @dash_app.callback(
        Output('download-abc', 'data'),
        [Input('btn-download-abc', 'n_clicks')],
        [State('date-range', 'start_date'),
         State('date-range', 'end_date'),
         State('sucursal-dropdown', 'value')],
        prevent_initial_call=True
    )
    def download_abc(n_clicks, start_date, end_date, sucursal):
        if n_clicks:
            df = analisis_abc(start_date, end_date, sucursal)
            if not df.empty:
                return generar_excel_desde_dataframe(df, f"analisis_abc_{sucursal}_{start_date}_a_{end_date}.xlsx")
        return None

    @dash_app.callback(
        Output('download-estacionalidad', 'data'),
        [Input('btn-download-estacionalidad', 'n_clicks')],
        [State('date-range', 'start_date'),
         State('date-range', 'end_date'),
         State('sucursal-dropdown', 'value')],
        prevent_initial_call=True
    )
    def download_estacionalidad(n_clicks, start_date, end_date, sucursal):
        if n_clicks:
            df = obtener_estacionalidad(start_date, end_date, sucursal)
            if not df.empty:
                return generar_excel_desde_dataframe(df, f"estacionalidad_{sucursal}_{start_date}_a_{end_date}.xlsx")
        return None

    @dash_app.callback(
        Output('download-inventario-ventas', 'data'),
        [Input('btn-download-inventario-ventas', 'n_clicks')],
        [State('date-range', 'start_date'),
         State('date-range', 'end_date'),
         State('sucursal-dropdown', 'value'),
         State('almacen-dropdown', 'value')],
        prevent_initial_call=True
    )
    def download_inventario_ventas(n_clicks, start_date, end_date, sucursal, almacen):
        if n_clicks:
            df = obtener_recomendacion_compra(start_date, end_date, sucursal, almacen)
            df = df[df['ventas_periodo'] > 0]
            if not df.empty:
                return generar_excel_desde_dataframe(df, f"inventario_ventas_{sucursal}_{almacen}_{start_date}_a_{end_date}.xlsx")
        return None

    @dash_app.callback(
        Output('download-dias-inventario', 'data'),
        [Input('btn-download-dias-inventario', 'n_clicks')],
        [State('date-range', 'start_date'),
         State('date-range', 'end_date'),
         State('sucursal-dropdown', 'value'),
         State('almacen-dropdown', 'value')],
        prevent_initial_call=True
    )
    def download_dias_inventario(n_clicks, start_date, end_date, sucursal, almacen):
        if n_clicks:
            df = obtener_dias_inventario(start_date, end_date, sucursal, almacen)
            if not df.empty:
                return generar_excel_desde_dataframe(df, f"dias_inventario_{sucursal}_{almacen}_{start_date}_a_{end_date}.xlsx")
        return None

    @dash_app.callback(
        Output('download-top-margen', 'data'),
        [Input('btn-download-top-margen', 'n_clicks')],
        [State('date-range', 'start_date'),
         State('date-range', 'end_date'),
         State('sucursal-dropdown', 'value'),
         State('almacen-dropdown', 'value')],
        prevent_initial_call=True
    )
    def download_top_margen(n_clicks, start_date, end_date, sucursal, almacen):
        if n_clicks:
            df = obtener_top_margenes(start_date, end_date, sucursal, almacen)
            if not df.empty:
                return generar_excel_desde_dataframe(df, f"top_margenes_{sucursal}_{almacen}_{start_date}_a_{end_date}.xlsx")
        return None

    # Callbacks de gráficos
    @dash_app.callback(
        Output('top-ventas-chart', 'figure'),
        [Input('date-range', 'start_date'),
         Input('date-range', 'end_date'),
         Input('sucursal-dropdown', 'value'),
         Input('almacen-dropdown', 'value')]
    )
    def update_top_ventas(start_date, end_date, sucursal, almacen):
        try:
            df = obtener_productos_top(start_date, end_date, sucursal, almacen).head(10)
            
            if df.empty:
                return go.Figure().add_annotation(text="No hay datos disponibles", 
                                                xref="paper", yref="paper", x=0.5, y=0.5, 
                                                showarrow=False, font=dict(size=20))
            
            fig = px.bar(df, x='Pr_Descripcion', y='ventas_totales', 
                         title='',
                         labels={'Pr_Descripcion': 'Producto', 'ventas_totales': 'Ventas Totales ($)'},
                         color='recomendacion',
                         color_discrete_map={
                             'COMPRAR URGENTE': '#dc3545',
                             'COMPRAR PRONTO': '#fd7e14', 
                             'INVENTARIO OK': '#28a745'
                         },
                         hover_data={'margen_porcentaje': ':.2f', 'existencia': True})
            
            fig.update_layout(
                xaxis_tickangle=-45, 
                showlegend=True,
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                hovermode='closest'
            )
            
            for i, row in df.iterrows():
                fig.add_annotation(
                    x=row['Pr_Descripcion'],
                    y=row['ventas_totales'],
                    text=f"{row['margen_porcentaje']}%",
                    showarrow=False,
                    yshift=10,
                    font=dict(size=9)
                )
                
            return fig
            
        except Exception as e:
            logger.error(f"Error en update_top_ventas: {e}")
            return go.Figure().add_annotation(text=f"Error: {str(e)}", 
                                            xref="paper", yref="paper", x=0.5, y=0.5, 
                                            showarrow=False, font=dict(size=16))

    @dash_app.callback(
        Output('top-rentabilidad-chart', 'figure'),
        [Input('date-range', 'start_date'),
         Input('date-range', 'end_date'),
         Input('sucursal-dropdown', 'value'),
         Input('almacen-dropdown', 'value')]
    )
    def update_top_rentabilidad(start_date, end_date, sucursal, almacen):
        try:
            df = obtener_productos_top(start_date, end_date, sucursal, almacen)
            df = df[df['utilidad_bruta'] > 0].nlargest(10, 'utilidad_bruta')
            
            if df.empty:
                return go.Figure().add_annotation(text="No hay datos de rentabilidad", 
                                                xref="paper", yref="paper", x=0.5, y=0.5, 
                                                showarrow=False, font=dict(size=16))
            
            fig = px.bar(df, x='Pr_Descripcion', y='utilidad_bruta', 
                         title='',
                         labels={'Pr_Descripcion': 'Producto', 'utilidad_bruta': 'Utilidad Bruta ($)'},
                         color='margen_porcentaje',
                         color_continuous_scale='Viridis',
                         hover_data={'margen_porcentaje': ':.2f', 'existencia': True})
            
            fig.update_layout(
                xaxis_tickangle=-45,
                coloraxis_colorbar=dict(title="Margen %")
            )
            
            return fig
            
        except Exception as e:
            logger.error(f"Error en update_top_rentabilidad: {e}")
            return go.Figure().add_annotation(text=f"Error: {str(e)}", 
                                            xref="paper", yref="paper", x=0.5, y=0.5, 
                                            showarrow=False, font=dict(size=16))

    @dash_app.callback(
        Output('recomendacion-compra-table', 'children'),
        [Input('date-range', 'start_date'),
         Input('date-range', 'end_date'),
         Input('sucursal-dropdown', 'value'),
         Input('almacen-dropdown', 'value')]
    )
    def update_recomendacion_table(start_date, end_date, sucursal, almacen):
        try:
            df = obtener_recomendacion_compra(start_date, end_date, sucursal, almacen)
            df_urgente = df[df['recomendacion'].isin(['COMPRAR URGENTE', 'COMPRAR PRONTO'])]
            
            if df_urgente.empty:
                return dbc.Alert("✅ No hay productos con recomendaciones urgentes en este momento.", 
                               color="success")
            
            df_urgente['dias_inventario'] = df_urgente['dias_inventario'].fillna(0).round(1)
            df_urgente['ventas_periodo'] = df_urgente['ventas_periodo'].astype(int)
            df_urgente['ventas_monetarias'] = df_urgente['ventas_monetarias'].round(2)
            
            table = dash_table.DataTable(
                columns=[
                    {'name': '🔍 Código Barras', 'id': 'pr_barras'},
                    {'name': '📦 Producto', 'id': 'Pr_Descripcion'},
                    {'name': '📊 Existencia', 'id': 'existencia_actual', 'type': 'numeric'},
                    {'name': '🛒 Ventas Periodo', 'id': 'ventas_periodo', 'type': 'numeric'},
                    {'name': '💰 Ventas ($)', 'id': 'ventas_monetarias', 'type': 'numeric', 'format': {'specifier': '$.2f'}},
                    {'name': '⏱️ Días Inventario', 'id': 'dias_inventario', 'type': 'numeric'},
                    {'name': '🚨 Recomendación', 'id': 'recomendacion'}
                ],
                data=df_urgente.to_dict('records'),
                style_table={'overflowX': 'auto', 'border': '1px solid #dee2e6'},
                style_cell={
                    'textAlign': 'left',
                    'padding': '12px',
                    'fontFamily': 'Arial, sans-serif',
                    'border': '1px solid #dee2e6'
                },
                style_header={
                    'backgroundColor': '#f8f9fa',
                    'fontWeight': 'bold',
                    'border': '1px solid #dee2e6'
                },
                style_data_conditional=[
                    {
                        'if': {'column_id': 'recomendacion', 'filter_query': '{recomendacion} = "COMPRAR URGENTE"'},
                        'backgroundColor': 'rgba(220, 53, 69, 0.1)',
                        'fontWeight': 'bold',
                        'color': '#dc3545'
                    },
                    {
                        'if': {'column_id': 'recomendacion', 'filter_query': '{recomendacion} = "COMPRAR PRONTO"'},
                        'backgroundColor': 'rgba(253, 126, 20, 0.1)',
                        'color': '#fd7e14'
                    },
                    {
                        'if': {'column_id': 'dias_inventario', 'filter_query': '{dias_inventario} < 7'},
                        'backgroundColor': 'rgba(220, 53, 69, 0.2)',
                        'fontWeight': 'bold'
                    }
                ],
                sort_action='native',
                filter_action='native',
                page_size=15,
                export_columns='all',
                export_format='xlsx'
            )
            
            return table
            
        except Exception as e:
            logger.error(f"Error en update_recomendacion_table: {e}")
            return dbc.Alert(f"❌ Error al cargar la tabla: {str(e)}", color="danger")

    @dash_app.callback(
        Output('tendencia-crecimiento-chart', 'figure'),
        [Input('sucursal-dropdown', 'value')]
    )
    def update_tendencia_crecimiento(sucursal):
        try:
            df = obtener_productos_tendencia(sucursal).head(15)
            
            if df.empty:
                return go.Figure().add_annotation(text="No hay datos de tendencia", 
                                                xref="paper", yref="paper", x=0.5, y=0.5, 
                                                showarrow=False, font=dict(size=16))
            
            fig = px.bar(df, x='Pr_Descripcion', y='tasa_crecimiento', 
                         title='',
                         labels={'Pr_Descripcion': 'Producto', 'tasa_crecimiento': 'Tasa de Crecimiento (%)'},
                         color='total_vendido',
                         color_continuous_scale='tealrose',
                         hover_data={'total_vendido': ':,d'})
            
            fig.update_layout(
                xaxis_tickangle=-45,
                coloraxis_colorbar=dict(title="Total Vendido")
            )
            
            return fig
            
        except Exception as e:
            logger.error(f"Error en update_tendencia_crecimiento: {e}")
            return go.Figure().add_annotation(text=f"Error: {str(e)}", 
                                            xref="paper", yref="paper", x=0.5, y=0.5, 
                                            showarrow=False, font=dict(size=16))

    @dash_app.callback(
        Output('abc-chart', 'figure'),
        [Input('date-range', 'start_date'),
         Input('date-range', 'end_date'),
         Input('sucursal-dropdown', 'value')]
    )
    def update_abc_chart(start_date, end_date, sucursal):
        try:
            df = analisis_abc(start_date, end_date, sucursal)
            
            if df.empty:
                return go.Figure().add_annotation(
                    text="No hay datos para análisis ABC",
                    xref="paper", yref="paper", x=0.5, y=0.5,
                    showarrow=False, font=dict(size=16, color="gray")
                )
            
            df_agrupado = df.groupby('categoria_abc').agg({
                'Pr_Cve_Producto': 'count',
                'ventas_totales': 'sum',
                'utilidad_bruta': 'sum'
            }).reset_index()
            
            df_agrupado.columns = ['categoria', 'cantidad_productos', 'ventas_totales', 'utilidad_total']
            df_agrupado['porcentaje_ventas'] = (df_agrupado['ventas_totales'] / df_agrupado['ventas_totales'].sum()) * 100
            df_agrupado['porcentaje_productos'] = (df_agrupado['cantidad_productos'] / df_agrupado['cantidad_productos'].sum()) * 100
            
            fig = go.Figure()
            
            fig.add_trace(go.Bar(
                name='Cantidad Productos',
                x=df_agrupado['categoria'],
                y=df_agrupado['cantidad_productos'],
                text=df_agrupado['cantidad_productos'].astype(str) + ' productos',
                textposition='auto',
                marker_color=['#28a745', '#ffc107', '#dc3545'],
                yaxis='y'
            ))
            
            fig.add_trace(go.Bar(
                name='Ventas Totales ($)',
                x=df_agrupado['categoria'],
                y=df_agrupado['ventas_totales'],
                text=['$' + f'{x:,.0f}' for x in df_agrupado['ventas_totales']],
                textposition='auto',
                marker_color=['#218838', '#e0a800', '#c82333'],
                opacity=0.7,
                yaxis='y2'
            ))
            
            for i, row in df_agrupado.iterrows():
                fig.add_annotation(
                    x=row['categoria'],
                    y=row['ventas_totales'] if i == 0 else row['ventas_totales'] / 2,
                    text=f"{row['porcentaje_ventas']:.1f}% ventas<br>{row['porcentaje_productos']:.1f}% productos",
                    showarrow=False,
                    font=dict(size=11, color='black'),
                    align='center'
                )
            
            fig.update_layout(
                title='',
                xaxis_title="Categoría ABC",
                yaxis=dict(
                    title="Cantidad de Productos",
                    titlefont=dict(color="#28a745"),
                    tickfont=dict(color="#28a745")
                ),
                yaxis2=dict(
                    title="Ventas Totales ($)",
                    titlefont=dict(color="#dc3545"),
                    tickfont=dict(color="#dc3545"),
                    overlaying="y",
                    side="right"
                ),
                barmode='group',
                hovermode='x unified',
                legend=dict(
                    orientation="h",
                    yanchor="bottom",
                    y=1.02,
                    xanchor="right",
                    x=1
                )
            )
            
            return fig
            
        except Exception as e:
            logger.error(f"Error en update_abc_chart: {e}")
            return go.Figure().add_annotation(
                text=f"Error: {str(e)}",
                xref="paper", yref="paper", x=0.5, y=0.5,
                showarrow=False, font=dict(size=16, color="red")
            )

    @dash_app.callback(
        Output('estacionalidad-chart', 'figure'),
        [Input('date-range', 'start_date'),
         Input('date-range', 'end_date'),
         Input('sucursal-dropdown', 'value')]
    )
    def update_estacionalidad_chart(start_date, end_date, sucursal):
        try:
            df = obtener_estacionalidad(start_date, end_date, sucursal)
            
            if df.empty:
                logger.warning(f"No hay datos de estacionalidad para el período {start_date} a {end_date}")
                fig = go.Figure()
                fig.add_annotation(
                    text="No hay datos de estacionalidad disponibles para el período seleccionado",
                    xref="paper", yref="paper", x=0.5, y=0.5,
                    showarrow=False, font=dict(size=16, color="gray")
                )
                fig.update_layout(
                    xaxis_title="Mes",
                    yaxis_title="Ventas Totales ($)",
                    height=400
                )
                return fig
            
            # Crear gráfico de estacionalidad mejorado
            fig = go.Figure()
            
            # Barras de ventas totales
            fig.add_trace(go.Bar(
                x=df['nombre_mes'],
                y=df['ventas_totales'],
                name='Ventas Totales',
                marker_color='#17a2b8',
                text=['$' + f'{x:,.0f}' for x in df['ventas_totales']],
                textposition='auto',
                hovertemplate=
                '<b>%{x}</b><br>' +
                'Ventas Totales: $%{y:,.2f}<br>' +
                'Cantidad Vendida: %{customdata[0]:,.0f}<br>' +
                'Productos: %{customdata[1]}<br>' +
                'Ticket Promedio: $%{customdata[2]:,.2f}' +
                '<extra></extra>',
                customdata=df[['cantidad_vendida', 'productos_vendidos', 'ticket_promedio']].values
            ))
            
            # Línea de cantidad vendida
            fig.add_trace(go.Scatter(
                x=df['nombre_mes'],
                y=df['cantidad_vendida'],
                name='Cantidad Vendida',
                yaxis='y2',
                mode='lines+markers',
                line=dict(color='#28a745', width=3),
                marker=dict(size=10, symbol='circle'),
                hovertemplate=
                '<b>%{x}</b><br>' +
                'Cantidad Vendida: %{y:,.0f}<br>' +
                '<extra></extra>'
            ))
            
            # Calcular promedio mensual
            promedio_ventas = df['ventas_totales'].mean()
            fig.add_hline(y=promedio_ventas, line_dash="dash", line_color="orange",
                         annotation_text=f"Promedio: ${promedio_ventas:,.0f}", 
                         annotation_position="bottom right")
            
            # Identificar meses pico
            mes_max = df.loc[df['ventas_totales'].idxmax(), 'nombre_mes']
            fig.add_vrect(
                x0=mes_max, x1=mes_max,
                fillcolor="rgba(255, 193, 7, 0.2)",
                layer="below",
                line_width=0,
                annotation_text="Pico",
                annotation_position="top left"
            )
            
            fig.update_layout(
                title='',
                xaxis_title="Mes",
                yaxis_title="Ventas Totales ($)",
                yaxis2=dict(
                    title="Cantidad Vendida",
                    overlaying='y',
                    side='right',
                    showgrid=False
                ),
                hovermode='x unified',
                legend=dict(
                    orientation="h",
                    yanchor="bottom",
                    y=1.02,
                    xanchor="right",
                    x=1
                ),
                height=500,
                bargap=0.15
            )
            
            return fig
            
        except Exception as e:
            logger.error(f"Error en update_estacionalidad_chart: {e}")
            fig = go.Figure()
            fig.add_annotation(
                text=f"Error al cargar datos de estacionalidad: {str(e)}",
                xref="paper", yref="paper", x=0.5, y=0.5,
                showarrow=False, font=dict(size=16, color="red")
            )
            return fig

    @dash_app.callback(
        Output('inventario-ventas-chart', 'figure'),
        [Input('date-range', 'start_date'),
         Input('date-range', 'end_date'),
         Input('sucursal-dropdown', 'value'),
         Input('almacen-dropdown', 'value')]
    )
    def update_inventario_ventas_chart(start_date, end_date, sucursal, almacen):
        try:
            df = obtener_recomendacion_compra(start_date, end_date, sucursal, almacen)
            df = df[df['ventas_periodo'] > 0]
            
            if df.empty:
                return go.Figure().add_annotation(text="No hay datos de inventario", 
                                                xref="paper", yref="paper", x=0.5, y=0.5, 
                                                showarrow=False, font=dict(size=16))
            
            df['dias_inventario'] = df['dias_inventario'].fillna(0).clip(lower=0)
            df['tamaño'] = df['dias_inventario'].apply(lambda x: min(x, 60))
            
            fig = px.scatter(df, x='ventas_periodo', y='existencia_actual',
                             size='tamaño', 
                             color='recomendacion',
                             hover_name='Pr_Descripcion', 
                             log_x=True,
                             size_max=40,
                             color_discrete_map={
                                 'COMPRAR URGENTE': '#dc3545',
                                 'COMPRAR PRONTO': '#fd7e14',
                                 'INVENTARIO OK': '#28a745'
                             },
                             labels={
                                 'ventas_periodo': 'Ventas del Periodo (escala log)',
                                 'existencia_actual': 'Existencia Actual',
                                 'tamaño': 'Días de Inventario',
                                 'recomendacion': 'Recomendación'
                             })
            
            fig.add_hline(y=30, line_dash="dot", line_color="blue", 
                         annotation_text="Inventario Ideal (30 días)")
            fig.add_vline(x=100, line_dash="dash", line_color="green",
                         annotation_text="Alta Rotación")
            
            fig.update_layout(
                title='',
                xaxis_title="Ventas del Periodo (escala logarítmica)",
                yaxis_title="Existencia Actual",
                legend_title="Recomendación",
                hovermode='closest'
            )
            
            return fig
            
        except Exception as e:
            logger.error(f"Error en update_inventario_ventas_chart: {e}")
            return go.Figure().add_annotation(text=f"Error: {str(e)}", 
                                            xref="paper", yref="paper", x=0.5, y=0.5, 
                                            showarrow=False, font=dict(size=16))

    @dash_app.callback(
        Output('dias-inventario-chart', 'figure'),
        [Input('date-range', 'start_date'),
         Input('date-range', 'end_date'),
         Input('sucursal-dropdown', 'value'),
         Input('almacen-dropdown', 'value')]
    )
    def update_dias_inventario_chart(start_date, end_date, sucursal, almacen):
        try:
            df = obtener_dias_inventario(start_date, end_date, sucursal, almacen)
            
            if df.empty:
                return go.Figure().add_annotation(
                    text="No hay datos de días de inventario disponibles",
                    xref="paper", yref="paper", x=0.5, y=0.5,
                    showarrow=False, font=dict(size=16, color="gray")
                )
            
            df = df[df['dias_inventario'].notna()].head(20)
            df = df.sort_values('dias_inventario', ascending=True)
            
            df['cobertura'] = pd.cut(df['dias_inventario'], 
                                    bins=[0, 7, 14, 30, 60, float('inf')],
                                    labels=['Crítico (<7)', 'Bajo (8-14)', 'Moderado (15-30)', 
                                           'Adecuado (31-60)', 'Excesivo (>60)'])
            
            fig = px.bar(df, 
                         x='Pr_Descripcion', 
                         y='dias_inventario',
                         color='cobertura',
                         color_discrete_map={
                             'Crítico (<7)': '#dc3545',
                             'Bajo (8-14)': '#fd7e14',
                             'Moderado (15-30)': '#ffc107',
                             'Adecuado (31-60)': '#17a2b8',
                             'Excesivo (>60)': '#28a745'
                         },
                         hover_data={
                             'existencia_actual': True,
                             'ventas_periodo': True,
                             'ventas_totales': ':.2f',
                             'margen_porcentaje': ':.2f'
                         },
                         labels={
                             'Pr_Descripcion': 'Producto',
                             'dias_inventario': 'Días de Inventario',
                             'cobertura': 'Nivel de Cobertura'
                         })
            
            fig.add_hline(y=30, line_dash="dash", line_color="green",
                         annotation_text="Objetivo 30 días", 
                         annotation_position="right")
            fig.add_hline(y=7, line_dash="dot", line_color="red",
                         annotation_text="Límite crítico", 
                         annotation_position="right")
            
            fig.update_layout(
                title='',
                xaxis_tickangle=-45,
                yaxis_title="Días de Inventario Disponible",
                legend_title="Nivel de Cobertura",
                hovermode='closest'
            )
            
            return fig
            
        except Exception as e:
            logger.error(f"Error en update_dias_inventario_chart: {e}")
            return go.Figure().add_annotation(
                text=f"Error: {str(e)}",
                xref="paper", yref="paper", x=0.5, y=0.5,
                showarrow=False, font=dict(size=16, color="red")
            )

    @dash_app.callback(
        Output('sin-movimiento-table', 'children'),
        [Input('sucursal-dropdown', 'value'),
         Input('almacen-dropdown', 'value')]
    )
    def update_sin_movimiento_table(sucursal, almacen):
        try:
            df = obtener_productos_sin_movimiento(sucursal, almacen)
            
            if df.empty:
                return dbc.Alert("✅ No hay datos disponibles.", color="info")
            
            # Filtrar solo productos sin movimiento
            df_sin_mov = df[df['categoria_movimiento'] != 'CON MOVIMIENTO']
            
            if df_sin_mov.empty:
                return dbc.Alert("✅ Todos los productos tienen movimiento en los últimos 365 días.", 
                               color="success")
            
            # Formatear columnas
            df_sin_mov['valor_inventario'] = df_sin_mov['valor_inventario'].round(2)
            df_sin_mov['ultima_venta'] = pd.to_datetime(df_sin_mov['ultima_venta']).dt.strftime('%Y-%m-%d')
            
            table = dash_table.DataTable(
                columns=[
                    {'name': '📦 Producto', 'id': 'Pr_Descripcion'},
                    {'name': '🔍 Código Barras', 'id': 'Pr_Barras'},
                    {'name': '📊 Existencia', 'id': 'existencia_actual', 'type': 'numeric'},
                    {'name': '💰 Valor Inventario ($)', 'id': 'valor_inventario', 'type': 'numeric', 'format': {'specifier': '$.2f'}},
                    {'name': '📅 Última Venta', 'id': 'ultima_venta'},
                    {'name': '🏷️ Categoría', 'id': 'categoria_movimiento'},
                    {'name': '🛒 Ventas 30d', 'id': 'ventas_30d', 'type': 'numeric'},
                    {'name': '🛒 Ventas 60d', 'id': 'ventas_60d', 'type': 'numeric'},
                    {'name': '🛒 Ventas 90d', 'id': 'ventas_90d', 'type': 'numeric'},
                    {'name': '🛒 Ventas 365d', 'id': 'ventas_365d', 'type': 'numeric'}
                ],
                data=df_sin_mov.to_dict('records'),
                style_table={'overflowX': 'auto', 'border': '1px solid #dee2e6'},
                style_cell={
                    'textAlign': 'left',
                    'padding': '12px',
                    'fontFamily': 'Arial, sans-serif',
                    'border': '1px solid #dee2e6'
                },
                style_header={
                    'backgroundColor': '#f8f9fa',
                    'fontWeight': 'bold',
                    'border': '1px solid #dee2e6'
                },
                style_data_conditional=[
                    {
                        'if': {'column_id': 'categoria_movimiento', 'filter_query': '{categoria_movimiento} = "SIN MOVIMIENTO 365D"'},
                        'backgroundColor': 'rgba(220, 53, 69, 0.2)',
                        'fontWeight': 'bold',
                        'color': '#dc3545'
                    },
                    {
                        'if': {'column_id': 'categoria_movimiento', 'filter_query': '{categoria_movimiento} = "SIN MOVIMIENTO 90D"'},
                        'backgroundColor': 'rgba(253, 126, 20, 0.2)',
                        'color': '#fd7e14',
                        'fontWeight': 'bold'
                    },
                    {
                        'if': {'column_id': 'categoria_movimiento', 'filter_query': '{categoria_movimiento} = "SIN MOVIMIENTO 60D"'},
                        'backgroundColor': 'rgba(255, 193, 7, 0.2)',
                        'color': '#856404',
                        'fontWeight': 'bold'
                    },
                    {
                        'if': {'column_id': 'categoria_movimiento', 'filter_query': '{categoria_movimiento} = "SIN MOVIMIENTO 30D"'},
                        'backgroundColor': 'rgba(23, 162, 184, 0.2)',
                        'color': '#0c5460',
                        'fontWeight': 'bold'
                    },
                    {
                        'if': {'column_id': 'valor_inventario', 'filter_query': '{valor_inventario} > 10000'},
                        'backgroundColor': 'rgba(108, 117, 125, 0.3)',
                        'fontWeight': 'bold'
                    }
                ],
                sort_action='native',
                filter_action='native',
                page_size=15,
                export_columns='all',
                export_format='xlsx'
            )
            
            # Agregar resumen
            resumen = dbc.Row([
                dbc.Col([
                    dbc.Card([
                        dbc.CardBody([
                            html.H6("📊 Resumen por Categoría", className="card-title"),
                            html.Div([
                                dbc.Row([
                                    dbc.Col([
                                        html.Div([
                                            html.H5(f"{len(df_sin_mov[df_sin_mov['categoria_movimiento'] == 'SIN MOVIMIENTO 30D'])}", className="mb-0"),
                                            html.Small("30 días", className="text-muted")
                                        ], className="text-center p-2 border rounded bg-light")
                                    ], md=3),
                                    dbc.Col([
                                        html.Div([
                                            html.H5(f"{len(df_sin_mov[df_sin_mov['categoria_movimiento'] == 'SIN MOVIMIENTO 60D'])}", className="mb-0"),
                                            html.Small("60 días", className="text-muted")
                                        ], className="text-center p-2 border rounded bg-light")
                                    ], md=3),
                                    dbc.Col([
                                        html.Div([
                                            html.H5(f"{len(df_sin_mov[df_sin_mov['categoria_movimiento'] == 'SIN MOVIMIENTO 90D'])}", className="mb-0"),
                                            html.Small("90 días", className="text-muted")
                                        ], className="text-center p-2 border rounded bg-light")
                                    ], md=3),
                                    dbc.Col([
                                        html.Div([
                                            html.H5(f"{len(df_sin_mov[df_sin_mov['categoria_movimiento'] == 'SIN MOVIMIENTO 365D'])}", className="mb-0"),
                                            html.Small("365 días", className="text-muted")
                                        ], className="text-center p-2 border rounded bg-light")
                                    ], md=3)
                                ]),
                                html.Hr(),
                                html.P(f"💰 Valor total inventario sin movimiento: ${df_sin_mov['valor_inventario'].sum():,.2f}", 
                                      className="font-weight-bold")
                            ])
                        ])
                    ], className="mb-3")
                ], md=12)
            ])
            
            return html.Div([resumen, table])
            
        except Exception as e:
            logger.error(f"Error en update_sin_movimiento_table: {e}")
            return dbc.Alert(f"❌ Error al cargar la tabla: {str(e)}", color="danger")

    @dash_app.callback(
        Output('last-update', 'children'),
        [Input('main-tabs', 'value')]
    )
    def update_last_updated(selected_tab):
        return datetime.now().strftime("%Y-%d-%m %H:%M:%S")
    
    @dash_app.callback(
        [Output('card-top-value', 'children'),
         Output('card-top-delta', 'children'),
         Output('card-urgentes-value', 'children'),
         Output('card-urgentes-delta', 'children'),
         Output('card-tendencia-value', 'children'),
         Output('card-tendencia-delta', 'children'),
         Output('card-inventario-value', 'children'),
         Output('card-inventario-delta', 'children')],
        [Input('date-range', 'start_date'),
         Input('date-range', 'end_date'),
         Input('sucursal-dropdown', 'value'),
         Input('almacen-dropdown', 'value')]
    )
    def update_metric_cards(start_date, end_date, sucursal, almacen):
        try:
            metricas = obtener_metricas_principales(start_date, end_date, sucursal, almacen)
            
            productos_top = metricas['productos_top']
            productos_urgentes = metricas['productos_urgentes']
            productos_tendencia = metricas['productos_tendencia']
            porcentaje_inventario_ok = metricas['porcentaje_inventario_ok']
            
            variacion_top = "+5%" if productos_top > 0 else "0%"
            variacion_urgentes = "-2%" if productos_urgentes > 0 else "0%"
            variacion_tendencia = "+12%" if productos_tendencia > 0 else "0%"
            variacion_inventario = f"+{porcentaje_inventario_ok - 80}%" if porcentaje_inventario_ok > 80 else "0%"
            
            return (
                str(productos_top), variacion_top,
                str(productos_urgentes), variacion_urgentes,
                str(productos_tendencia), variacion_tendencia,
                f"{porcentaje_inventario_ok}%", variacion_inventario
            )
            
        except Exception as e:
            logger.error(f"Error actualizando tarjetas de métricas: {e}")
            return "0", "+0%", "0", "+0%", "0", "+0%", "0%", "+0%"

    return dash_app