from dash import Dash, dcc, html, Input, Output, callback, State, dash_table
import dash_bootstrap_components as dbc
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from sqlalchemy import create_engine, text
from datetime import datetime, timedelta
import logging
import io

def init_dash_compra_ideal_lite(flask_app):
    """Versión PRO Completa - Sistema de Decisión Automática + Estacionalidad"""
    
    dash_app = Dash(
        __name__,
        server=flask_app,
        url_base_pathname='/compra_ideal_lite/',
        external_stylesheets=[dbc.themes.BOOTSTRAP],
        suppress_callback_exceptions=True
    )
    
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger(__name__)
    
    # Conexión a BD
    def get_engine():
        try:
            DATABASE_URI = "mssql+pyodbc://sa:S%40na%2As1@CRONOS/DB_SANFALIFE_SS?driver=ODBC+Driver+17+for+SQL+Server"
            return create_engine(DATABASE_URI)
        except Exception as e:
            logger.error(f"Error BD: {e}")
            return None

    engine = get_engine()

    def ejecutar_query(query, params=None):
        try:
            with engine.connect() as conn:
                return pd.read_sql(text(query), conn, params=params)
        except Exception as e:
            logger.error(f"Error: {e}")
            return pd.DataFrame()

    def formatear_fecha_sql(fecha):
        """Convierte fecha a formato YYYYMMDD"""
        if fecha is None:
            return None
        if isinstance(fecha, str):
            fecha = fecha.split('T')[0] if 'T' in fecha else fecha
            try:
                fecha_dt = datetime.strptime(fecha, '%Y-%m-%d')
                return fecha_dt.strftime('%Y%m%d')
            except:
                try:
                    fecha_dt = datetime.strptime(fecha, '%Y-%d-%m')
                    return fecha_dt.strftime('%Y%m%d')
                except:
                    return fecha.replace('-', '')
        if isinstance(fecha, (datetime, pd.Timestamp)):
            return fecha.strftime('%Y%m%d')
        return str(fecha).replace('-', '')

    # ========== FUNCIONES DE DATOS ==========
    
    def obtener_sucursales():
        query = "SELECT DISTINCT sc_cve_Sucursal as codigo, Sc_Descripcion as nombre FROM sucursal WHERE sc_cve_Sucursal IS NOT NULL"
        df = ejecutar_query(query)
        if not df.empty:
            return [{'label': f"{row['nombre']} ({row['codigo']})", 'value': row['codigo']} for _, row in df.iterrows()]
        return [{'label': 'Principal (0001)', 'value': '0001'}]

    def obtener_almacenes(sucursal):
        if not sucursal:
            return [{'label': 'Principal (0001)', 'value': '0001'}]
        query = "SELECT DISTINCT al_cve_Almacen as codigo, al_Descripcion as nombre FROM almacen WHERE sc_cve_Sucursal = :sucursal"
        df = ejecutar_query(query, {'sucursal': sucursal})
        if not df.empty:
            return [{'label': f"{row['nombre']} ({row['codigo']})", 'value': row['codigo']} for _, row in df.iterrows()]
        return [{'label': 'Principal (0001)', 'value': '0001'}]

    def obtener_metricas(fecha_ini, fecha_fin, sucursal, almacen, canal='todos'):
        fecha_ini = formatear_fecha_sql(fecha_ini)
        fecha_fin = formatear_fecha_sql(fecha_fin)
        almacen = almacen or '0001'
        
        # Filtro de canal
        filtro_canal = ""
        if canal == 'menudeo':
            filtro_canal = "AND c.cl_esquema_precio IN (1, 2, 3)"
        elif canal == 'mayoreo':
            filtro_canal = "AND c.cl_esquema_precio IN (4, 5)"
        
        q_top = f"""
        SELECT COUNT(*) as total FROM (
            SELECT TOP 10 v.Pr_Cve_Producto
            FROM venta v
            LEFT JOIN cliente c ON v.cl_cve_cliente = c.cl_cve_cliente
            WHERE v.Es_Cve_Estado <> 'CA' AND v.Sc_cve_Sucursal = :sucursal
            {filtro_canal}
            AND v.vn_fecha BETWEEN :fecha_ini AND :fecha_fin
            GROUP BY v.Pr_Cve_Producto
        ) t
        """
        df_top = ejecutar_query(q_top, {'fecha_ini': fecha_ini, 'fecha_fin': fecha_fin, 'sucursal': sucursal})
        
        q_urg = f"""
        SELECT COUNT(DISTINCT e.Pr_Cve_Producto) as total
        FROM existencia e
        WHERE e.sc_cve_Sucursal = :sucursal AND e.al_cve_Almacen = :almacen
        AND e.ex_Cantidad_control_1 < 10
        """
        df_urg = ejecutar_query(q_urg, {'sucursal': sucursal, 'almacen': almacen})
        
        q_inv = f"""
        SELECT ISNULL(ROUND(CAST(SUM(CASE WHEN e.ex_Cantidad_control_1 >= 20 THEN 1 ELSE 0 END) AS FLOAT) * 100.0 / NULLIF(COUNT(*), 0), 0), 0) as pct
        FROM existencia e
        WHERE e.sc_cve_Sucursal = :sucursal AND e.al_cve_Almacen = :almacen
        """
        df_inv = ejecutar_query(q_inv, {'sucursal': sucursal, 'almacen': almacen})
        
        return {
            'top': int(df_top['total'].iloc[0]) if not df_top.empty else 0,
            'urgentes': int(df_urg['total'].iloc[0]) if not df_urg.empty else 0,
            'inventario_ok': float(df_inv['pct'].iloc[0]) if not df_inv.empty and df_inv['pct'].iloc[0] is not None else 0
        }

    def obtener_top_por_temporada(fecha_ini, fecha_fin, sucursal, canal='todos'):
        """Top 5 productos por temporada (Primavera, Verano, Otoño, Invierno)"""
        fecha_ini = formatear_fecha_sql(fecha_ini)
        fecha_fin = formatear_fecha_sql(fecha_fin)
        
        # Filtro de canal
        filtro_canal = ""
        if canal == 'menudeo':
            filtro_canal = "AND c.cl_esquema_precio IN (1, 2, 3)"
        elif canal == 'mayoreo':
            filtro_canal = "AND c.cl_esquema_precio IN (4, 5)"
        
        query = f"""
        WITH ventas_por_temporada AS (
            SELECT 
                p.Pr_Descripcion as Producto,
                CASE 
                    WHEN MONTH(v.vn_fecha) IN (12, 1, 2) THEN '❄️ Invierno'
                    WHEN MONTH(v.vn_fecha) IN (3, 4, 5) THEN '🌸 Primavera'
                    WHEN MONTH(v.vn_fecha) IN (6, 7, 8) THEN '☀️ Verano'
                    WHEN MONTH(v.vn_fecha) IN (9, 10, 11) THEN '🍂 Otoño'
                END as Temporada,
                SUM(v.Vn_Precio_Neto_Importe) as Ventas_Totales,
                SUM(v.Vn_Cantidad_Control_1) as Cantidad_Vendida
            FROM venta v
            JOIN producto p ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            LEFT JOIN cliente c ON v.cl_cve_cliente = c.cl_cve_cliente
            WHERE v.Es_Cve_Estado <> 'CA' 
                AND v.Sc_cve_Sucursal = :sucursal
                {filtro_canal}
                AND v.vn_fecha BETWEEN :fecha_ini AND :fecha_fin
            GROUP BY 
                p.Pr_Descripcion,
                CASE 
                    WHEN MONTH(v.vn_fecha) IN (12, 1, 2) THEN '❄️ Invierno'
                    WHEN MONTH(v.vn_fecha) IN (3, 4, 5) THEN '🌸 Primavera'
                    WHEN MONTH(v.vn_fecha) IN (6, 7, 8) THEN '☀️ Verano'
                    WHEN MONTH(v.vn_fecha) IN (9, 10, 11) THEN '🍂 Otoño'
                END
        ),
        ranked AS (
            SELECT 
                *,
                ROW_NUMBER() OVER (PARTITION BY Temporada ORDER BY Ventas_Totales DESC) as rank
            FROM ventas_por_temporada
        )
        SELECT 
            Temporada,
            Producto,
            Ventas_Totales,
            Cantidad_Vendida,
            rank
        FROM ranked
        WHERE rank <= 5
        ORDER BY 
            CASE Temporada
                WHEN '❄️ Invierno' THEN 1
                WHEN '🌸 Primavera' THEN 2
                WHEN '☀️ Verano' THEN 3
                WHEN '🍂 Otoño' THEN 4
            END,
            rank
        """
        return ejecutar_query(query, {'fecha_ini': fecha_ini, 'fecha_fin': fecha_fin, 'sucursal': sucursal})

    def obtener_recomendaciones_avanzadas(fecha_ini, fecha_fin, sucursal, almacen, canal='todos'):
        """Sistema de decisión automática con días entre ventas, días sin rotación y compra sugerida"""
        fecha_ini = formatear_fecha_sql(fecha_ini)
        fecha_fin = formatear_fecha_sql(fecha_fin)
        almacen = almacen or '0001'
        
        # Filtro de canal
        filtro_canal = ""
        join_cliente = ""
        if canal == 'menudeo':
            filtro_canal = "AND c.cl_esquema_precio IN (1, 2, 3)"
            join_cliente = "LEFT JOIN cliente c ON v.cl_cve_cliente = c.cl_cve_cliente"
        elif canal == 'mayoreo':
            filtro_canal = "AND c.cl_esquema_precio IN (4, 5)"
            join_cliente = "LEFT JOIN cliente c ON v.cl_cve_cliente = c.cl_cve_cliente"
        
        query = f"""
        WITH ventas_periodo AS (
            -- Ventas DENTRO del período seleccionado
            SELECT 
                v.Pr_Cve_Producto,
                p.Pr_Descripcion AS Producto,
                v.vn_fecha,
                v.Vn_Cantidad_Control_1,
                v.Vn_Precio_Neto_Importe,
                LAG(v.vn_fecha) OVER (PARTITION BY v.Pr_Cve_Producto ORDER BY v.vn_fecha) AS fecha_venta_anterior
            FROM venta v
            INNER JOIN producto p ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            {join_cliente}
            WHERE v.Es_Cve_Estado <> 'CA' 
                AND v.Sc_cve_Sucursal = :sucursal
                {filtro_canal}
                AND v.vn_fecha BETWEEN :fecha_ini AND :fecha_fin
                AND v.vn_fecha <= GETDATE() -- Ignorar fechas futuras
        ),
        ultima_venta_historica AS (
            -- Última venta REAL histórica (ignorando fechas futuras)
            SELECT 
                v.Pr_Cve_Producto,
                MAX(v.vn_fecha) AS fecha_ultima_venta_real
            FROM venta v
            {join_cliente}
            WHERE v.Es_Cve_Estado <> 'CA' 
                AND v.Sc_cve_Sucursal = :sucursal
                {filtro_canal}
                AND v.vn_fecha <= GETDATE() -- Solo fechas hasta hoy
            GROUP BY v.Pr_Cve_Producto
        ),
        metricas_periodo AS (
            SELECT 
                vp.Pr_Cve_Producto,
                vp.Producto,
                COUNT(DISTINCT vp.vn_fecha) AS dias_con_venta,
                SUM(vp.Vn_Cantidad_Control_1) AS ventas_totales,
                SUM(vp.Vn_Precio_Neto_Importe) AS ventas_monetarias,
                AVG(DATEDIFF(DAY, vp.fecha_venta_anterior, vp.vn_fecha)) AS Dias_Entre_Ventas,
                COUNT(*) AS numero_transacciones,
                MIN(vp.vn_fecha) AS primera_venta_periodo,
                MAX(vp.vn_fecha) AS ultima_venta_periodo
            FROM ventas_periodo vp
           
            GROUP BY vp.Pr_Cve_Producto, vp.Producto
        ),
        inventario_actual AS (
            SELECT 
                e.Pr_Cve_Producto,
                ISNULL(e.ex_Cantidad_control_1, 0) AS Existencia,
                ISNULL(e.ex_Costo_Promedio, 0) AS Costo_Promedio
            FROM existencia e
            WHERE e.sc_cve_Sucursal = :sucursal 
                AND e.al_cve_Almacen = :almacen
        ),
        calculos_finales AS (
            SELECT 
                mp.Pr_Cve_Producto,
                mp.Producto,
                ISNULL(ia.Existencia, 0) AS Existencia,
                mp.ventas_totales,
                mp.ventas_monetarias,
                mp.dias_con_venta,
                mp.Dias_Entre_Ventas,
                mp.primera_venta_periodo,
                mp.ultima_venta_periodo,
                uv.fecha_ultima_venta_real,
                
                -- Días sin rotación CORREGIDO (contra hoy, solo fechas reales)
                DATEDIFF(DAY, uv.fecha_ultima_venta_real, GETDATE()) AS Dias_Sin_Rotacion,
                
                -- Velocidad de venta diaria en el período
                CAST(mp.ventas_totales AS FLOAT) / NULLIF(DATEDIFF(DAY, :fecha_ini, :fecha_fin) + 1, 0) AS Venta_Diaria,
                
                -- Días de inventario actual
                CASE 
                    WHEN mp.ventas_totales = 0 THEN NULL
                    ELSE ROUND(CAST(ISNULL(ia.Existencia, 0) AS FLOAT) / 
                        (CAST(mp.ventas_totales AS FLOAT) / (DATEDIFF(DAY, :fecha_ini, :fecha_fin) + 1)), 1)
                END AS Dias_Inventario,
                
                -- Compra sugerida
                ROUND(
                    (CAST(mp.ventas_totales AS FLOAT) / 
                    (DATEDIFF(DAY, :fecha_ini, :fecha_fin) + 1) * 30 * 1.2) - ISNULL(ia.Existencia, 0),
                    0
                ) AS Compra_Sugerida,
                
                -- Inversión sugerida
                ROUND(
                    ((CAST(mp.ventas_totales AS FLOAT) / 
                    (DATEDIFF(DAY, :fecha_ini, :fecha_fin) + 1) * 30 * 1.2) - ISNULL(ia.Existencia, 0)) 
                    * ISNULL(ia.Costo_Promedio, 0),
                    0
                ) AS Inversion_Sugerida

            FROM metricas_periodo mp
            INNER JOIN inventario_actual ia ON ia.Pr_Cve_Producto = mp.Pr_Cve_Producto
            LEFT JOIN ultima_venta_historica uv ON mp.Pr_Cve_Producto = uv.Pr_Cve_Producto
        )
        SELECT 
            Producto,
            Existencia,
            ventas_totales AS Ventas_Periodo,
            ventas_monetarias AS Ventas_Monetarias,
            ROUND(Venta_Diaria, 2) AS Venta_Diaria_Promedio,
            Dias_Entre_Ventas,
            Dias_Inventario,
            Dias_Sin_Rotacion,
            Compra_Sugerida,
            Inversion_Sugerida,
            primera_venta_periodo,
            ultima_venta_periodo,
            fecha_ultima_venta_real,
            
            -- RECOMENDACIÓN INTELIGENTE CORREGIDA
            
            CASE 
                -- ========== PRODUCTOS SIN VENTAS EN EL PERÍODO ==========
                WHEN ventas_totales = 0 THEN 
                    CASE 
                        WHEN Dias_Sin_Rotacion > 180 THEN '🔴 DESCATALOGAR - SIN VENTAS EN +6 MESES'
                        WHEN Dias_Sin_Rotacion BETWEEN 91 AND 180 THEN '🟠 CRÍTICO - SIN VENTAS ENTRE 3 Y 6 MESES'
                        WHEN Dias_Sin_Rotacion BETWEEN 61 AND 90 THEN '🟡 ALERTA - SIN VENTAS ENTRE 2 Y 3 MESES'
                        WHEN Dias_Sin_Rotacion BETWEEN 31 AND 60 THEN '⚠️ BAJA ROTACIÓN - SIN VENTAS ENTRE 1 Y 2 MESES'
                        WHEN Dias_Sin_Rotacion BETWEEN 1 AND 30 THEN '📉 ROTACIÓN LENTA - SIN VENTAS EN ÚLTIMO MES'
                        ELSE '🆕 PRODUCTO NUEVO - SIN HISTORIAL'
                    END
                
                -- ========== PRODUCTOS CON VENTAS ==========
                -- Ventas muy espaciadas
                WHEN Dias_Entre_Ventas > 30 THEN '⚠️ BAJA ROTACION - VENTA MUY ESPACIADA'
                
                -- Exceso de inventario
                WHEN Dias_Inventario > 90 THEN '⚠️ BAJA ROTACION - EXCESO STOCK'
                WHEN Dias_Inventario BETWEEN 60 AND 90 THEN '⚠️ STOCK ELEVADO - REDUCIR COMPRA'
                
                -- ALTA ROTACIÓN - COMPRAR
                WHEN Dias_Entre_Ventas < 7 AND Existencia < 20 THEN '🔥 COMPRAR URGENTE - ALTA ROTACION'
                WHEN Dias_Entre_Ventas < 15 AND Existencia < 15 THEN '🟡 COMPRAR PRONTO - ROTACION MEDIA'
                
                -- Stock óptimo
                WHEN Dias_Inventario BETWEEN 15 AND 45 THEN '✅ INVENTARIO ÓPTIMO'
                
                -- Pedidos grandes
                WHEN Compra_Sugerida > 100 AND Dias_Entre_Ventas < 10 THEN '📦 PEDIDO GRANDE RECOMENDADO'
                WHEN Inversion_Sugerida > 50000 THEN '💰 INVERSIÓN ALTA - VALIDAR'
                
                ELSE 'ℹ️ MONITOREAR NORMAL'
            END AS Recomendacion,
            
            -- Prioridad
            CASE 
                WHEN ventas_totales = 0 AND Dias_Sin_Rotacion > 365 THEN 1
                WHEN Dias_Entre_Ventas > 30 THEN 2
                WHEN Dias_Entre_Ventas < 7 AND Existencia < 20 THEN 2
                WHEN Dias_Entre_Ventas < 15 AND Existencia < 15 THEN 3
                ELSE 4
            END AS Prioridad
            
        FROM calculos_finales
        WHERE ventas_totales > 0 OR Existencia > 0
        ORDER BY Prioridad, Dias_Entre_Ventas ASC, Compra_Sugerida DESC
        """
        
        df = ejecutar_query(query, {
            'fecha_ini': fecha_ini, 
            'fecha_fin': fecha_fin, 
            'sucursal': sucursal, 
            'almacen': almacen
        })
        
        return df

    def obtener_top_ventas(fecha_ini, fecha_fin, sucursal, almacen, canal='todos'):
        fecha_ini = formatear_fecha_sql(fecha_ini)
        fecha_fin = formatear_fecha_sql(fecha_fin)
        almacen = almacen or '0001'
        
        # Filtro de canal
        filtro_canal = ""
        if canal == 'menudeo':
            filtro_canal = "AND c.cl_esquema_precio IN (1, 2, 3)"
        elif canal == 'mayoreo':
            filtro_canal = "AND c.cl_esquema_precio IN (4, 5)"
        
        query = f"""
        SELECT TOP 10000
            p.Pr_Descripcion as Producto,
            ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) as Ventas,
            ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) as Cantidad,
            ISNULL(e.ex_Cantidad_control_1, 0) as Existencia,
            CASE WHEN ISNULL(e.ex_Cantidad_control_1, 0) < 10 THEN 'Urgente'
                 WHEN ISNULL(e.ex_Cantidad_control_1, 0) < 20 THEN 'Pronto'
                 ELSE 'OK' END as Nivel
        FROM producto p
        LEFT JOIN venta v ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            AND v.Es_Cve_Estado <> 'CA' AND v.Sc_cve_Sucursal = :sucursal
            AND v.vn_fecha BETWEEN :fecha_ini AND :fecha_fin
        LEFT JOIN cliente c ON v.cl_cve_cliente = c.cl_cve_cliente
        LEFT JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto
            AND e.sc_cve_Sucursal = :sucursal AND e.al_cve_Almacen = :almacen
        WHERE 1=1 {filtro_canal.replace('AND', 'AND') if filtro_canal else ''}
        GROUP BY p.Pr_Descripcion, e.ex_Cantidad_control_1
        HAVING ISNULL(SUM(v.Vn_Precio_Neto_Importe), 0) > 0
        ORDER BY Ventas DESC
        """
        return ejecutar_query(query, {'fecha_ini': fecha_ini, 'fecha_fin': fecha_fin, 'sucursal': sucursal, 'almacen': almacen})

    def obtener_abc(fecha_ini, fecha_fin, sucursal, canal='todos'):
        fecha_ini = formatear_fecha_sql(fecha_ini)
        fecha_fin = formatear_fecha_sql(fecha_fin)
        
        # Filtro de canal
        filtro_canal = ""
        if canal == 'menudeo':
            filtro_canal = "AND c.cl_esquema_precio IN (1, 2, 3)"
        elif canal == 'mayoreo':
            filtro_canal = "AND c.cl_esquema_precio IN (4, 5)"
        
        query = f"""
        WITH ventas AS (
            SELECT p.Pr_Descripcion as Producto, SUM(v.Vn_Precio_Neto_Importe) as Ventas
            FROM venta v
            JOIN producto p ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            LEFT JOIN cliente c ON v.cl_cve_cliente = c.cl_cve_cliente
            WHERE v.Es_Cve_Estado <> 'CA' AND v.Sc_cve_Sucursal = :sucursal
            {filtro_canal}
            AND v.vn_fecha BETWEEN :fecha_ini AND :fecha_fin
            GROUP BY p.Pr_Descripcion
        ),
        total AS (SELECT SUM(Ventas) as Total FROM ventas)
        SELECT Producto, Ventas, Ventas / Total as Porcentaje,
               SUM(Ventas / Total) OVER (ORDER BY Ventas DESC) as Acumulado,
               CASE WHEN SUM(Ventas / Total) OVER (ORDER BY Ventas DESC) <= 0.8 THEN 'A'
                    WHEN SUM(Ventas / Total) OVER (ORDER BY Ventas DESC) <= 0.95 THEN 'B'
                    ELSE 'C' END as Categoria
        FROM ventas, total
        ORDER BY Ventas DESC
        """
        return ejecutar_query(query, {'fecha_ini': fecha_ini, 'fecha_fin': fecha_fin, 'sucursal': sucursal})

    def obtener_dias_inventario(fecha_ini, fecha_fin, sucursal, almacen, canal='todos'):
        fecha_ini = formatear_fecha_sql(fecha_ini)
        fecha_fin = formatear_fecha_sql(fecha_fin)
        almacen = almacen or '0001'
        
        # Filtro de canal
        filtro_canal = ""
        if canal == 'menudeo':
            filtro_canal = "AND c.cl_esquema_precio IN (1, 2, 3)"
        elif canal == 'mayoreo':
            filtro_canal = "AND c.cl_esquema_precio IN (4, 5)"
        
        query = f"""
        SELECT TOP 10000
            p.Pr_Descripcion as Producto,
            ISNULL(e.ex_Cantidad_control_1, 0) as Existencia,
            ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) as Ventas,
            ROUND(CAST(ISNULL(e.ex_Cantidad_control_1, 0) AS FLOAT) * DATEDIFF(DAY, :fecha_ini, :fecha_fin) / 
                  NULLIF(CAST(ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) AS FLOAT), 0), 1) as Dias_Inventario
        FROM producto p
        LEFT JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto
            AND e.sc_cve_Sucursal = :sucursal AND e.al_cve_Almacen = :almacen
        LEFT JOIN venta v ON v.Pr_Cve_Producto = p.Pr_Cve_Producto
            AND v.Es_Cve_Estado <> 'CA' AND v.Sc_cve_Sucursal = :sucursal
            AND v.vn_fecha BETWEEN :fecha_ini AND :fecha_fin
        LEFT JOIN cliente c ON v.cl_cve_cliente = c.cl_cve_cliente
        WHERE 1=1 {filtro_canal.replace('AND', 'AND') if filtro_canal else ''}
        GROUP BY p.Pr_Descripcion, e.ex_Cantidad_control_1
        HAVING ISNULL(e.ex_Cantidad_control_1, 0) > 0 AND ISNULL(SUM(v.Vn_Cantidad_Control_1), 0) > 0
        ORDER BY Dias_Inventario ASC
        """
        return ejecutar_query(query, {'fecha_ini': fecha_ini, 'fecha_fin': fecha_fin, 'sucursal': sucursal, 'almacen': almacen})

    def obtener_productos_muertos_con_dinero(sucursal, almacen, canal='todos'):
        """🔴 Detección de productos 'muertos con dinero invertido'"""
        almacen = almacen or '0001'
        
        # Filtro de canal (si aplica a ventas)
        filtro_canal = ""
        if canal != 'todos':
            if canal == 'menudeo':
                filtro_canal = "AND c.cl_esquema_precio IN (1, 2, 3)"
            elif canal == 'mayoreo':
                filtro_canal = "AND c.cl_esquema_precio IN (4, 5)"
        
        query = f"""
        WITH ultima_venta AS (
            SELECT 
                p.Pr_Cve_Producto,
                p.Pr_Descripcion as Producto,
                MAX(v.vn_fecha) as fecha_ultima_venta,
                ISNULL(e.ex_Cantidad_control_1, 0) as Existencia,
                ISNULL(e.ex_Cantidad_control_1 * e.ex_Costo_Promedio, 0) as Valor_Inventario,
                DATEDIFF(DAY, MAX(v.vn_fecha), GETDATE()) as dias_sin_venta
            FROM producto p
            LEFT JOIN venta v ON p.pr_cve_producto = v.pr_cve_producto
                AND v.Es_Cve_Estado <> 'CA'
                AND v.Sc_cve_Sucursal = :sucursal
            LEFT JOIN cliente c ON v.cl_cve_cliente = c.cl_cve_cliente
            INNER JOIN existencia e ON e.Pr_Cve_Producto = p.Pr_Cve_Producto
                AND e.sc_cve_Sucursal = :sucursal 
                AND e.al_cve_Almacen = :almacen
            WHERE 
                p.Pr_Barras NOT LIKE '%_PCC%'
                AND p.Pr_Unidad_Compra <> 'SR'
                AND ISNULL(e.ex_Cantidad_control_1, 0) > 0
                {filtro_canal}
            GROUP BY 
                p.Pr_Cve_Producto,
                p.Pr_Descripcion,
                e.ex_Cantidad_control_1,
                e.ex_Costo_Promedio
        )
        SELECT TOP 20
            Producto,
            Existencia,
            Valor_Inventario,
            dias_sin_venta,
            fecha_ultima_venta,
            CASE 
                WHEN dias_sin_venta >= 365 THEN '💀 MUERTO +1 AÑO'
                WHEN dias_sin_venta >= 180 THEN '⚠️ CRÍTICO 6-12 MESES'
                WHEN dias_sin_venta >= 90 THEN '🟡 LENTO 3-6 MESES'
                ELSE '📉 BAJA ROTACIÓN'
            END AS Estado,
            ROUND(Valor_Inventario * 0.15 * (dias_sin_venta / 365.0), 0) as Perdida_Oportunidad_Estimada
        FROM ultima_venta
        WHERE dias_sin_venta >= 90
        ORDER BY dias_sin_venta DESC, Valor_Inventario DESC
        """
        return ejecutar_query(query, {'sucursal': sucursal, 'almacen': almacen})

    def obtener_orden_compra_automatica(fecha_ini, fecha_fin, sucursal, almacen, canal='todos', presupuesto_maximo=100000):
        """🤖 Genera orden de compra automática priorizada"""
        df = obtener_recomendaciones_avanzadas(fecha_ini, fecha_fin, sucursal, almacen, canal)
        
        if df.empty:
            return pd.DataFrame()
        
        df_compra = df[df['Recomendacion'].str.contains('COMPRAR|PEDIDO', case=False, na=False)].copy()
        
        if df_compra.empty:
            return pd.DataFrame()
        
        df_compra = df_compra.sort_values(['Prioridad', 'Venta_Diaria_Promedio'], ascending=[True, False])
        
        df_compra['Compra_Final'] = df_compra['Compra_Sugerida']
        df_compra['Compra_Final'] = df_compra['Compra_Final'].clip(lower=0, upper=None)
        
        df_compra['Inversion_Final'] = df_compra['Compra_Final'] * (df_compra['Inversion_Sugerida'] / df_compra['Compra_Sugerida'].clip(lower=1))
        df_compra['Inversion_Final'] = df_compra['Inversion_Final'].fillna(0)
        
        inversion_acumulada = 0
        for idx in df_compra.index:
            if inversion_acumulada + df_compra.loc[idx, 'Inversion_Final'] > presupuesto_maximo:
                if inversion_acumulada < presupuesto_maximo:
                    disponible = presupuesto_maximo - inversion_acumulada
                    factor = disponible / df_compra.loc[idx, 'Inversion_Final']
                    df_compra.loc[idx, 'Compra_Final'] = df_compra.loc[idx, 'Compra_Final'] * factor
                    df_compra.loc[idx, 'Inversion_Final'] = disponible
                else:
                    df_compra.loc[idx, 'Compra_Final'] = 0
                    df_compra.loc[idx, 'Inversion_Final'] = 0
                break
            inversion_acumulada += df_compra.loc[idx, 'Inversion_Final']
        
        df_compra = df_compra[df_compra['Compra_Final'] > 0]
        
        return df_compra[['Producto', 'Existencia', 'Venta_Diaria_Promedio', 'Dias_Entre_Ventas', 
                          'Compra_Final', 'Inversion_Final', 'Recomendacion']]

    def exportar_a_excel(dfs_dict, nombre_archivo):
        """Exporta múltiples DataFrames a Excel"""
        output = io.BytesIO()
        
        try:
            with pd.ExcelWriter(output, engine='openpyxl') as writer:
                for sheet_name, df in dfs_dict.items():
                    if df is not None and sheet_name != 'metadata':
                        if isinstance(df, pd.DataFrame) and not df.empty:
                            df.to_excel(writer, sheet_name=sheet_name[:31], index=False)
                            
                            worksheet = writer.sheets[sheet_name[:31]]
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
                        elif isinstance(df, pd.DataFrame) and df.empty:
                            df_empty = pd.DataFrame({'Mensaje': ['No hay datos disponibles para este reporte']})
                            df_empty.to_excel(writer, sheet_name=sheet_name[:31], index=False)
                
                metadata = pd.DataFrame({
                    'Parametro': ['Fecha Generacion', 'Sucursal', 'Almacen', 'Periodo', 'Canal'],
                    'Valor': [
                        datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                        dfs_dict.get('metadata', {}).get('sucursal', 'N/A'),
                        dfs_dict.get('metadata', {}).get('almacen', 'N/A'),
                        f"{dfs_dict.get('metadata', {}).get('fecha_ini', 'N/A')} a {dfs_dict.get('metadata', {}).get('fecha_fin', 'N/A')}",
                        dfs_dict.get('metadata', {}).get('canal', 'N/A')
                    ]
                })
                metadata.to_excel(writer, sheet_name='Metadatos', index=False)
            
            excel_data = output.getvalue()
            return dcc.send_bytes(excel_data, filename=nombre_archivo)
        
        except Exception as e:
            logger.error(f"Error en exportar_a_excel: {e}")
            output_error = io.BytesIO()
            df_error = pd.DataFrame({'Error': [str(e)]})
            with pd.ExcelWriter(output_error, engine='openpyxl') as writer:
                df_error.to_excel(writer, sheet_name='Error', index=False)
            return dcc.send_bytes(output_error.getvalue(), filename="error_exportacion.xlsx")

    # ========== LAYOUT COMPLETO ==========
    dash_app.layout = dbc.Container([
        html.H1("🏥 Compra Ideal - Sistema de Decisión Automática + Estacionalidad", className="text-primary mb-3 mt-2"),
        
        dbc.Row([
            dbc.Col(dcc.Dropdown(id='sucursal', options=obtener_sucursales(), value='0001', placeholder="Sucursal"), md=2),
            dbc.Col(dcc.Dropdown(id='almacen', options=[], value='0001', placeholder="Almacén"), md=2),
            dbc.Col(dcc.DatePickerRange(id='fechas', start_date='2024-01-01', end_date='2024-12-31', display_format='YYYY-MM-DD'), md=3),
            dbc.Col(dcc.Dropdown(id='filtro_rapido', options=[
                {'label': '30 días', 'value': 30}, {'label': '90 días', 'value': 90},
                {'label': 'Año actual', 'value': 'ytd'}, {'label': '2024', 'value': '2024'}
            ], placeholder="Rápido"), md=2),
            dbc.Col(dcc.Dropdown(id='canal_venta', options=[
                {'label': '🏪 Todos los Canales', 'value': 'todos'},
                {'label': '🛍️ Menudeo (Esquema 1-3)', 'value': 'menudeo'},
                {'label': '📦 Mayoreo (Esquema 4-5)', 'value': 'mayoreo'}
            ], value='todos', placeholder="Canal de Venta"), md=2),
            dbc.Col(dbc.Button("🤖 Generar Orden de Compra", id="btn_orden_compra", color="primary", className="w-100"), md=2),
            dbc.Col(dbc.Button("📥 Exportar Todo", id="btn_exportar", color="success", className="w-100"), md=1),
        ], className="mb-3"),
        
        dcc.Download(id="download_excel"),
        dcc.Store(id='store_orden_compra', data={}),
        
        # KPIs
        dbc.Row([
            dbc.Col(dbc.Card([dbc.CardBody([html.H6("🏆 Top Productos"), html.H3(id="top_val", className="text-primary")])], className="text-center shadow-sm"), md=3),
            dbc.Col(dbc.Card([dbc.CardBody([html.H6("🚨 Urgentes"), html.H3(id="urg_val", className="text-danger")])], className="text-center shadow-sm"), md=3),
            dbc.Col(dbc.Card([dbc.CardBody([html.H6("✅ Inventario OK"), html.H3(id="inv_val", className="text-success")])], className="text-center shadow-sm"), md=3),
            dbc.Col(dbc.Card([dbc.CardBody([html.H6("💀 Productos Muertos"), html.H3(id="muertos_val", className="text-warning")])], className="text-center shadow-sm"), md=3),
        ], className="mb-4"),
        
        # Sección: Recomendaciones por categoría
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader("🔴 PARA ELIMINAR (DESCATALOGAR)", style={'backgroundColor': '#dc3545', 'color': 'white'}),
                    dbc.CardBody(html.Div(id="tabla_descatologar"))
                ], className="mb-3")
            ], md=12)
        ]),
        
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader("⚠️ REDUCIR COMPRA (BAJA ROTACIÓN)", style={'backgroundColor': '#fd7e14', 'color': 'white'}),
                    dbc.CardBody(html.Div(id="tabla_baja_rotacion"))
                ], className="mb-3")
            ], md=6),
            
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader("🔥 COMPRAR (ALTA ROTACIÓN)", style={'backgroundColor': '#28a745', 'color': 'white'}),
                    dbc.CardBody(html.Div(id="tabla_comprar"))
                ], className="mb-3")
            ], md=6),
        ]),
        
        # 🌸 ESTACIONALIDAD
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader("🌍 TOP PRODUCTOS POR TEMPORADA", style={'backgroundColor': '#6f42c1', 'color': 'white'}),
                    dbc.CardBody(dcc.Graph(id='top_temporada'))
                ], className="mb-3")
            ], md=12)
        ]),
        
        # Orden de compra automática
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader("🤖 ORDEN DE COMPRA AUTOMÁTICA", style={'backgroundColor': '#17a2b8', 'color': 'white'}),
                    dbc.CardBody(html.Div(id="orden_compra_automatica"))
                ], className="mb-3")
            ], md=12)
        ]),
        
        # Productos muertos con dinero
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader("💀 PRODUCTOS MUERTOS CON DINERO INVERTIDO", style={'backgroundColor': '#6c757d', 'color': 'white'}),
                    dbc.CardBody(html.Div(id="productos_muertos"))
                ], className="mb-3")
            ], md=12)
        ]),
        
        # Gráficos adicionales
        dbc.Row([
            dbc.Col(dbc.Card([dbc.CardHeader("💰 Top 10 Ventas"), dbc.CardBody(dcc.Graph(id='top_ventas'))]), md=6),
            dbc.Col(dbc.Card([dbc.CardHeader("📊 Análisis ABC"), dbc.CardBody(dcc.Graph(id='abc'))]), md=6),
        ], className="mb-3"),
        
        dbc.Row([
            dbc.Col(dbc.Card([dbc.CardHeader("⏱️ Días de Inventario (menor = más urgente)"), dbc.CardBody(dcc.Graph(id='dias_inv'))]), md=12),
        ], className="mb-3"),
        
        html.Footer(html.Small(f"Actualizado: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", className="text-muted"), className="text-center mt-3")
    ], fluid=True)

    # ========== CALLBACKS ==========
    
    @dash_app.callback(Output('almacen', 'options'), Input('sucursal', 'value'))
    def update_almacenes(sucursal):
        return obtener_almacenes(sucursal)
    
    @dash_app.callback(Output('fechas', 'start_date'), Output('fechas', 'end_date'), Input('filtro_rapido', 'value'))
    def update_fechas(opcion):
        hoy = datetime.now()
        if opcion == 30:
            return (hoy - timedelta(days=30)).strftime('%Y-%m-%d'), hoy.strftime('%Y-%m-%d')
        if opcion == 90:
            return (hoy - timedelta(days=90)).strftime('%Y-%m-%d'), hoy.strftime('%Y-%m-%d')
        if opcion == 'ytd':
            return datetime(hoy.year, 1, 1).strftime('%Y-%m-%d'), hoy.strftime('%Y-%m-%d')
        if opcion == '2024':
            return '2024-01-01', '2024-12-31'
        return '2024-01-01', '2024-12-31'
    
    @dash_app.callback(
        [Output('top_val', 'children'), Output('urg_val', 'children'), 
         Output('inv_val', 'children'), Output('muertos_val', 'children')],
        [Input('fechas', 'start_date'), Input('fechas', 'end_date'), 
         Input('sucursal', 'value'), Input('almacen', 'value'),
         Input('canal_venta', 'value')]
    )
    def update_metricas(ini, fin, suc, alm, canal):
        m = obtener_metricas(ini, fin, suc, alm, canal)
        df_muertos = obtener_productos_muertos_con_dinero(suc, alm, canal)
        muertos = len(df_muertos) if not df_muertos.empty else 0
        return m['top'], m['urgentes'], f"{m['inventario_ok']}%", muertos
    
    # Callback para las tres tablas de recomendaciones
    @dash_app.callback(
        [Output('tabla_descatologar', 'children'),
        Output('tabla_baja_rotacion', 'children'),
        Output('tabla_comprar', 'children')],
        [Input('fechas', 'start_date'), Input('fechas', 'end_date'), 
        Input('sucursal', 'value'), Input('almacen', 'value'),
        Input('canal_venta', 'value')]
    )
    def update_tablas_recomendaciones(ini, fin, suc, alm, canal):
        df = obtener_recomendaciones_avanzadas(ini, fin, suc, alm, canal)
        
        if df.empty:
            return (dbc.Alert("No hay datos", color="info"), 
                dbc.Alert("No hay datos", color="info"), 
                dbc.Alert("No hay datos", color="info"))
        
        df_criticos = df[df['Recomendacion'].str.contains('DESCATALOGAR', case=False, na=False)]
        df_lentos = df[df['Recomendacion'].str.contains('BAJA ROTACION|EXCESO STOCK|STOCK ELEVADO', case=False, na=False)]
        df_compra = df[df['Recomendacion'].str.contains('COMPRAR|PEDIDO', case=False, na=False)]
        
        def crear_tabla(df_tabla, titulo, color_header):
            if df_tabla.empty:
                return dbc.Alert(f"✅ No hay productos para {titulo.lower()}", color="success")
            
            # Columnas base para todas las tablas
            columnas = [
                html.Th("Producto"), html.Th("Existencia"), 
                html.Th("Ventas Período"), html.Th("Días entre ventas"),
                html.Th("Días sin Rotación"),
                html.Th("Días inventario"), html.Th("Compra sugerida"),
                html.Th("Recomendación")
            ]
            
            return dbc.Table([
                html.Thead(html.Tr(columnas)),
                html.Tbody([
                    html.Tr([
                        html.Td(row['Producto'][:40], title=row['Producto']),
                        html.Td(f"{row['Existencia']:,.0f}", style={'textAlign': 'right'}),
                        html.Td(f"{row['Ventas_Periodo']:,.0f}", style={'textAlign': 'right'}),
                        html.Td(f"{row['Dias_Entre_Ventas']:.0f}" if pd.notna(row['Dias_Entre_Ventas']) else 'N/A', 
                            style={'textAlign': 'right', 'fontWeight': 'bold'}),
                        html.Td(f"{row['Dias_Sin_Rotacion']:.0f}" if pd.notna(row.get('Dias_Sin_Rotacion')) else 'N/A', 
                            style={'textAlign': 'right', 'fontWeight': 'bold',
                                    'color': '#dc3545' if row.get('Dias_Sin_Rotacion', 0) > 90 else '#fd7e14' if row.get('Dias_Sin_Rotacion', 0) > 30 else '#28a745'}),
                        html.Td(f"{row['Dias_Inventario']:.0f}" if pd.notna(row['Dias_Inventario']) else 'N/A', 
                            style={'textAlign': 'right'}),
                        html.Td(f"{row['Compra_Sugerida']:,.0f}" if pd.notna(row['Compra_Sugerida']) and row['Compra_Sugerida'] > 0 else '0', 
                            style={'textAlign': 'right'}),
                        html.Td(row['Recomendacion'], style={'fontWeight': 'bold'})
                    ]) for _, row in df_tabla.head(15).iterrows()
                ])
            ], bordered=True, hover=True, size='sm', striped=True)
        
        return (crear_tabla(df_criticos, "Descatálogar", "#dc3545"),
                crear_tabla(df_lentos, "Baja Rotación", "#fd7e14"),
                crear_tabla(df_compra, "Comprar", "#28a745"))
    
    # 🌸 CALLBACK DE ESTACIONALIDAD
    @dash_app.callback(Output('top_temporada', 'figure'), 
                    [Input('fechas', 'start_date'), Input('fechas', 'end_date'), 
                     Input('sucursal', 'value'), Input('canal_venta', 'value')])
    def update_top_temporada(ini, fin, suc, canal):
        df = obtener_top_por_temporada(ini, fin, suc, canal)
        if df.empty:
            return go.Figure().add_annotation(text="Sin datos", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)
        
        colores_temporada = {
            '❄️ Invierno': '#4a90e2',
            '🌸 Primavera': '#ff69b4',
            '☀️ Verano': '#ffa500',
            '🍂 Otoño': '#8b4513'
        }
        
        fig = px.bar(df, x='Temporada', y='Ventas_Totales', color='Producto',
                    text='Ventas_Totales',
                    labels={'Ventas_Totales': 'Ventas ($)', 'Temporada': ''},
                    title="🏆 Top 5 Productos por Temporada",
                    barmode='group',
                    color_discrete_sequence=px.colors.qualitative.Set3)
        
        fig.update_traces(texttemplate='$%{text:,.0f}', textposition='outside')
        fig.update_layout(height=450, showlegend=True, legend_title_text='Producto',
                        xaxis_title="", yaxis_title="Ventas (MXN)",
                        plot_bgcolor='white', paper_bgcolor='white')
        
        fig.update_xaxes(tickangle=0)
        
        return fig
    
    @dash_app.callback(Output('orden_compra_automatica', 'children'),
                      Input('btn_orden_compra', 'n_clicks'),
                      [State('fechas', 'start_date'), State('fechas', 'end_date'),
                       State('sucursal', 'value'), State('almacen', 'value'),
                       State('canal_venta', 'value')],
                      prevent_initial_call=True)
    def generar_orden_compra(n_clicks, ini, fin, suc, alm, canal):
        if not n_clicks:
            return dbc.Alert("🖱️ Haz clic en 'Generar Orden de Compra' para ver la recomendación", color="info")
        
        df_orden = obtener_orden_compra_automatica(ini, fin, suc, alm, canal, presupuesto_maximo=100000)
        
        if df_orden.empty:
            return dbc.Alert("✅ No hay productos que requieran compra en este momento", color="success")
        
        inversion_total = df_orden['Inversion_Final'].sum()
        
        return html.Div([
            dbc.Alert(f"💰 Inversión total sugerida: ${inversion_total:,.0f} MXN", color="primary", className="mb-2"),
            dbc.Table([
                html.Thead(html.Tr([
                    html.Th("Producto"), html.Th("Stock actual"), 
                    html.Th("Venta diaria"), html.Th("Días entre ventas"),
                    html.Th("Cantidad a comprar"), html.Th("Inversión"), 
                    html.Th("Recomendación")
                ])),
                html.Tbody([
                    html.Tr([
                        html.Td(row['Producto'][:40]),
                        html.Td(f"{row['Existencia']:,.0f}", style={'textAlign': 'right'}),
                        html.Td(f"{row['Venta_Diaria_Promedio']:.1f}", style={'textAlign': 'right'}),
                        html.Td(f"{row['Dias_Entre_Ventas']:.0f}", style={'textAlign': 'right'}),
                        html.Td(f"{row['Compra_Final']:,.0f}", style={'textAlign': 'right', 'fontWeight': 'bold'}),
                        html.Td(f"${row['Inversion_Final']:,.0f}", style={'textAlign': 'right'}),
                        html.Td(row['Recomendacion'], style={'fontSize': '0.9rem'})
                    ]) for _, row in df_orden.iterrows()
                ])
            ], bordered=True, hover=True, size='sm', striped=True)
        ])
    
    @dash_app.callback(Output('productos_muertos', 'children'),
                      [Input('sucursal', 'value'), Input('almacen', 'value'),
                       Input('canal_venta', 'value')])
    def update_productos_muertos(suc, alm, canal):
        df = obtener_productos_muertos_con_dinero(suc, alm, canal)
        
        if df.empty:
            return dbc.Alert("✅ No hay productos con más de 90 días sin movimiento", color="success")
        
        inversion_total = df['Valor_Inventario'].sum()
        perdida_total = df['Perdida_Oportunidad_Estimada'].sum()
        
        return html.Div([
            dbc.Row([
                dbc.Col(dbc.Alert(f"💰 Capital invertido: ${inversion_total:,.0f} MXN", color="danger"), md=6),
                dbc.Col(dbc.Alert(f"📉 Pérdida estimada: ${perdida_total:,.0f} MXN", color="warning"), md=6),
            ], className="mb-2"),
            dbc.Table([
                html.Thead(html.Tr([
                    html.Th("Producto"), html.Th("Existencia"), 
                    html.Th("Valor inventario"), html.Th("Días sin venta"),
                    html.Th("Estado"), html.Th("Pérdida estimada")
                ])),
                html.Tbody([
                    html.Tr([
                        html.Td(row['Producto'][:40]),
                        html.Td(f"{row['Existencia']:,.0f}", style={'textAlign': 'right'}),
                        html.Td(f"${row['Valor_Inventario']:,.0f}", style={'textAlign': 'right'}),
                        html.Td(f"{row['dias_sin_venta']} días", style={'textAlign': 'right', 'fontWeight': 'bold'}),
                        html.Td(row['Estado']),
                        html.Td(f"${row['Perdida_Oportunidad_Estimada']:,.0f}", style={'textAlign': 'right'})
                    ]) for _, row in df.iterrows()
                ])
            ], bordered=True, hover=True, size='sm', striped=True)
        ])
    
    @dash_app.callback(Output('top_ventas', 'figure'), 
                      [Input('fechas', 'start_date'), Input('fechas', 'end_date'), 
                       Input('sucursal', 'value'), Input('almacen', 'value'),
                       Input('canal_venta', 'value')])
    def update_top(ini, fin, suc, alm, canal):
        df = obtener_top_ventas(ini, fin, suc, alm, canal)
        if df.empty:
            return go.Figure().add_annotation(text="Sin datos", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)
        color_map = {'Urgente': '#dc3545', 'Pronto': '#fd7e14', 'OK': '#28a745'}
        fig = px.bar(df, x='Producto', y='Ventas', color='Nivel', color_discrete_map=color_map,
                     labels={'Producto': '', 'Ventas': 'Ventas ($)'},
                     hover_data={'Cantidad': True, 'Existencia': True})
        fig.update_layout(xaxis_tickangle=-45, showlegend=False, height=400)
        return fig
    
    @dash_app.callback(Output('abc', 'figure'), 
                      [Input('fechas', 'start_date'), Input('fechas', 'end_date'), 
                       Input('sucursal', 'value'), Input('canal_venta', 'value')])
    def update_abc(ini, fin, suc, canal):
        df = obtener_abc(ini, fin, suc, canal)
        if df.empty:
            return go.Figure().add_annotation(text="Sin datos", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)
        df_abc = df.groupby('Categoria').agg({'Ventas': 'sum'}).reset_index()
        colors = {'A': '#28a745', 'B': '#ffc107', 'C': '#dc3545'}
        fig = px.pie(df_abc, values='Ventas', names='Categoria', color='Categoria', color_discrete_map=colors,
                     title=f"Total: ${df['Ventas'].sum():,.0f}", hole=0.3)
        fig.update_layout(height=400)
        return fig
    
    @dash_app.callback(Output('dias_inv', 'figure'), 
                      [Input('fechas', 'start_date'), Input('fechas', 'end_date'), 
                       Input('sucursal', 'value'), Input('almacen', 'value'),
                       Input('canal_venta', 'value')])
    def update_dias(ini, fin, suc, alm, canal):
        df = obtener_dias_inventario(ini, fin, suc, alm, canal)
        if df.empty:
            return go.Figure().add_annotation(text="Sin datos", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)
        fig = px.bar(df, x='Producto', y='Dias_Inventario', color='Dias_Inventario', 
                     color_continuous_scale='RdYlGn_r',
                     labels={'Producto': '', 'Dias_Inventario': 'Días de Inventario'},
                     hover_data={'Existencia': True, 'Ventas': True})
        fig.add_hline(y=30, line_dash="dash", line_color="green", annotation_text="🎯 Objetivo 30d")
        fig.add_hline(y=7, line_dash="dot", line_color="red", annotation_text="🚨 Crítico")
        fig.update_layout(xaxis_tickangle=-45, height=400)
        return fig
    
    @dash_app.callback(
        Output('download_excel', 'data'),
        Input('btn_exportar', 'n_clicks'),
        [State('fechas', 'start_date'), State('fechas', 'end_date'),
         State('sucursal', 'value'), State('almacen', 'value'),
         State('canal_venta', 'value')],
        prevent_initial_call=True
    )
    def exportar_todo(n_clicks, ini, fin, suc, alm, canal):
        if n_clicks and n_clicks > 0:
            try:
                dfs = {}
                
                df_rec = obtener_recomendaciones_avanzadas(ini, fin, suc, alm, canal)
                dfs['Recomendaciones_Avanzadas'] = df_rec if not df_rec.empty else pd.DataFrame({'Mensaje': ['Sin datos']})
                
                # Estacionalidad
                df_temp = obtener_top_por_temporada(ini, fin, suc, canal)
                dfs['Top_Por_Temporada'] = df_temp if not df_temp.empty else pd.DataFrame({'Mensaje': ['Sin datos']})
                
                df_criticos = df_rec[df_rec['Recomendacion'].str.contains('DESCATALOGAR', case=False, na=False)] if not df_rec.empty else pd.DataFrame()
                dfs['Para_Eliminar'] = df_criticos if not df_criticos.empty else pd.DataFrame({'Mensaje': ['Sin productos para eliminar']})
                
                df_baja = df_rec[df_rec['Recomendacion'].str.contains('BAJA ROTACION|EXCESO STOCK', case=False, na=False)] if not df_rec.empty else pd.DataFrame()
                # Asegurar que la columna Dias_Sin_Rotacion esté presente en el Excel de Baja Rotación
                if not df_baja.empty and 'Dias_Sin_Rotacion' in df_baja.columns:
                    df_baja_export = df_baja[['Producto', 'Existencia', 'Ventas_Periodo', 'Dias_Entre_Ventas', 
                                             'Dias_Sin_Rotacion', 'Dias_Inventario', 'Compra_Sugerida', 'Recomendacion']]
                else:
                    df_baja_export = df_baja
                dfs['Baja_Rotacion'] = df_baja_export if not df_baja_export.empty else pd.DataFrame({'Mensaje': ['Sin productos con baja rotación']})
                
                df_compra = df_rec[df_rec['Recomendacion'].str.contains('COMPRAR|PEDIDO', case=False, na=False)] if not df_rec.empty else pd.DataFrame()
                dfs['Comprar'] = df_compra if not df_compra.empty else pd.DataFrame({'Mensaje': ['Sin productos para comprar']})
                
                df_orden = obtener_orden_compra_automatica(ini, fin, suc, alm, canal)
                dfs['Orden_Compra'] = df_orden if not df_orden.empty else pd.DataFrame({'Mensaje': ['Sin orden de compra generada']})
                
                df_muertos = obtener_productos_muertos_con_dinero(suc, alm, canal)
                dfs['Productos_Muertos'] = df_muertos if not df_muertos.empty else pd.DataFrame({'Mensaje': ['Sin productos muertos']})
                
                df_top = obtener_top_ventas(ini, fin, suc, alm, canal)
                dfs['Top_Ventas'] = df_top if not df_top.empty else pd.DataFrame({'Mensaje': ['Sin datos']})
                
                df_abc = obtener_abc(ini, fin, suc, canal)
                dfs['Analisis_ABC'] = df_abc if not df_abc.empty else pd.DataFrame({'Mensaje': ['Sin datos']})
                
                df_dias = obtener_dias_inventario(ini, fin, suc, alm, canal)
                dfs['Dias_Inventario'] = df_dias if not df_dias.empty else pd.DataFrame({'Mensaje': ['Sin datos']})
                
                metadata = {
                    'sucursal': suc,
                    'almacen': alm,
                    'canal': canal,
                    'fecha_ini': ini,
                    'fecha_fin': fin,
                    'fecha_generacion': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                }
                dfs['metadata'] = metadata
                
                nombre = f"reporte_decision_automatica_{suc}_{alm}_{canal}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
                return exportar_a_excel(dfs, nombre)
                
            except Exception as e:
                logger.error(f"Error en exportación: {e}", exc_info=True)
                df_error = pd.DataFrame({'Error': [str(e)]})
                return exportar_a_excel({'Error': df_error, 'metadata': {'error': str(e)}}, 
                                       f"error_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx")
        
        return None

    return dash_app