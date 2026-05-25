from dash import Dash, dcc, html, Input, Output, State, callback_context, exceptions, dash_table, ClientsideFunction
import dash_bootstrap_components as dbc
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from sqlalchemy import create_engine
from datetime import datetime, timedelta
from flask_caching import Cache
import os
import logging
from dateutil.relativedelta import relativedelta
from dash.dash_table.Format import Format, Scheme, Symbol
import base64
import io

# Configuración de logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configuración
DATABASE_URI = os.getenv('DATABASE_URI', "mssql+pyodbc://sa:S%40na%2As1@26.88.149.22/DB_SANFALIFE_SS?driver=ODBC+Driver+17+for+SQL+Server")
META_DEFAULT = 2200000  # Meta de ventas por defecto

# Estilos personalizados
CUSTOM_STYLES = {
    'card': {
        'borderRadius': '10px',
        'boxShadow': '0 4px 6px rgba(0, 0, 0, 0.1)'
    },
    'kpi': {
        'fontSize': '1.8rem',
        'fontWeight': 'bold'
    },
    'positive': {
        'color': '#28a745'  # Verde
    },
    'negative': {
        'color': '#dc3545'  # Rojo
    },
    'neutral': {
        'color': '#6c757d'  # Gris
    },
    'search-highlight': {
        'backgroundColor': '#fffde7',
        'fontWeight': 'bold'
    }
}

# Conexión a la base de datos
engine = create_engine(
    DATABASE_URI,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    pool_recycle=3600
)

# Funciones auxiliares
def obtener_rango_fechas():
    try:
        query = "SELECT MIN(vn_Fecha) AS min_fecha, MAX(vn_Fecha) AS max_fecha FROM Venta_Encabezado"
        df = pd.read_sql(query, engine)
        return df['min_fecha'][0], df['max_fecha'][0]
    except Exception as e:
        logger.error(f"Error al obtener rango de fechas: {e}")
        return datetime(2020, 1, 1).date(), datetime.today().date()

def obtener_rango_mes_actual():
    hoy = datetime.today()
    start = datetime(hoy.year, hoy.month, 1)
    end = (start + relativedelta(months=1)) - timedelta(days=1)
    return start.date(), end.date()

def formatear_moneda(valor):
    return f"${valor:,.2f}"

def formatear_porcentaje(valor):
    return f"{valor:.2f}%"

def ejecutar_consulta_ventas_pagos(fecha_inicio, fecha_fin, vendedor=None):
    try:
        # CORREGIDO: Formato de fechas YYYY-MM-DD
        fecha_inicio_sql = pd.to_datetime(fecha_inicio).strftime('%Y-%d-%m')
        fecha_fin_sql = pd.to_datetime(fecha_fin).strftime('%Y-%d-%m')

        logger.info(f"Consultando datos desde {fecha_inicio_sql} hasta {fecha_fin_sql}")

        # CONSULTA MEJORADA - CONSOLIDAR VENTAS Y DEVOLUCIONES POR FOLIO
        query_principal = """
        WITH VentasBase AS (
            -- VENTAS ACTIVAS
            SELECT 
                v.Vn_Cve_Vendedor,
                ve.Vn_Descripcion AS vendedor,
                CAST(v.vn_fecha AS DATE) AS vn_fecha,
                LTRIM(RTRIM(v.Vn_Folio)) AS Vn_Folio,
                SUM(v.Vn_Precio_Neto_Importe) AS venta_bruta,
                SUM(CASE WHEN v.Vn_Unidad_Costo <> 'SR' THEN v.Vn_Precio_Neto_Importe ELSE 0 END) AS venta_productos,
                SUM(CASE WHEN v.Vn_Unidad_Costo = 'SR' THEN v.Vn_Precio_Neto_Importe ELSE 0 END) AS venta_servicios,
                SUM(v.Vn_Cantidad_Control_1) AS cantidad_vendida,
                COUNT(DISTINCT v.Vn_Folio) AS tickets,
                SUM(v.Vn_costo_Importe * 
                    CASE 
                        WHEN v.Vn_Impuesto_Factor = 0.160000000 THEN 1.16
                        WHEN v.Vn_Impuesto_Factor = 0.080000000 THEN 1.08
                        WHEN v.Vn_Impuesto_Factor = 0.000000000 THEN 1.00
                        ELSE 1.00
                    END) AS costo_ventas,
                ISNULL(CAST(ve.Vn_UserDef_3 AS FLOAT), 0) AS meta,
                0 AS venta_devolucion,
                0 AS costo_devolucion
            FROM Venta v
            JOIN vendedor ve ON ve.vn_cve_vendedor = v.vn_cve_vendedor
            WHERE v.Es_Cve_Estado <> 'CA'
            AND v.vn_fecha BETWEEN ? AND ? 
            AND v.vn_cve_Vendedor <> '0000000008'
            {filtro_vendedor}
            GROUP BY v.Vn_Cve_Vendedor, ve.Vn_Descripcion, CAST(v.vn_fecha AS DATE), LTRIM(RTRIM(v.Vn_Folio)), ve.Vn_UserDef_3
        ),
        DevolucionesBase AS (
            -- DEVOLUCIONES POR FOLIO DE VENTA ORIGINAL
            SELECT 
                dc.Dc_Documento AS Vn_Folio,
                SUM(dc.dc_precio_neto_importe) * -1 AS venta_devolucion,
                SUM(dc.Dc_Costo_Importe) * -1 AS costo_devolucion
            FROM devolucion_cliente dc
            JOIN vendedor ve ON ve.vn_cve_vendedor = dc.Vn_Cve_Vendedor 
            WHERE dc.Es_Cve_Estado = 'AC'
            AND dc.Dc_Fecha BETWEEN ? AND ? 
            AND dc.Vn_Cve_Vendedor <> '0000000008'
            {filtro_vendedor_devol}
            GROUP BY dc.Dc_Documento
        ),
        VentasConDevoluciones AS (
            SELECT 
                v.Vn_Cve_Vendedor,
                v.vendedor,
                v.vn_fecha,
                v.Vn_Folio,
                v.meta,
                v.venta_bruta,
                v.venta_productos,
                v.venta_servicios,
                v.cantidad_vendida,
                v.tickets,
                v.costo_ventas,
                COALESCE(d.venta_devolucion, 0) AS venta_devolucion,
                COALESCE(d.costo_devolucion, 0) AS costo_devolucion,
                (v.venta_bruta + COALESCE(d.venta_devolucion, 0)) AS ventas_netas
            FROM VentasBase v
            LEFT JOIN DevolucionesBase d ON v.Vn_Folio = d.Vn_Folio
        )
        SELECT * FROM VentasConDevoluciones
        WHERE ventas_netas != 0  -- Excluir ventas que fueron completamente devueltas
        ORDER BY vn_fecha DESC, vendedor, Vn_Folio
        """
        
        # Preparar parámetros
        params = []
        filtro_vendedor = ""
        filtro_vendedor_devol = ""
        
        if vendedor:
            filtro_vendedor = "AND ve.Vn_Descripcion = ?"
            filtro_vendedor_devol = "AND ve.Vn_Descripcion = ?"
            params.append(vendedor)
        
        # Parámetros para ambas consultas
        params = [fecha_inicio_sql, fecha_fin_sql] + params + [fecha_inicio_sql, fecha_fin_sql]
        if vendedor:
            params.append(vendedor)
        
        # Ejecutar consulta principal
        df = pd.read_sql(
            query_principal.format(
                filtro_vendedor=filtro_vendedor, 
                filtro_vendedor_devol=filtro_vendedor_devol
            ),
            engine,
            params=tuple(params)
        )
        
        if df.empty:
            logger.info("No se encontraron datos para el rango especificado")
            return pd.DataFrame()

        logger.info(f"Datos obtenidos: {len(df)} registros de ventas")

        # Calcular métricas adicionales
        df['util_bruta'] = df['ventas_netas'] - (df['costo_ventas'] + df['costo_devolucion'])
        df['rentabilidad'] = (df['util_bruta'] / df['ventas_netas'].replace(0, 1)) * 100
        
        # CONSULTA DE PAGOS
        if len(df) > 0:
            # Obtener folios únicos de ventas
            folios_ventas = df['Vn_Folio'].unique()
            
            if len(folios_ventas) > 0:
                # Limpiar folios
                folios_limpios = []
                for folio in folios_ventas:
                    if pd.notna(folio):
                        folio_str = str(folio).strip()
                        folio_limpio = folio_str.replace('-', '').replace(' ', '')
                        if folio_limpio:
                            folios_limpios.append(folio_limpio)
                
                if folios_limpios:
                    folios_str = ",".join([f"'{folio}'" for folio in folios_limpios])
                    
                    pagos_query = f"""
                    SELECT 
                        CxC_Documento,
                        REPLACE(REPLACE(LTRIM(RTRIM(CxC_Documento)), '-', ''), ' ', '') as folio_limpio,
                        SUM(pc_importe) AS total_pagos
                    FROM CxC_Pagos 
                    WHERE REPLACE(REPLACE(LTRIM(RTRIM(CxC_Documento)), '-', ''), ' ', '') IN ({folios_str})
                    GROUP BY CxC_Documento, REPLACE(REPLACE(LTRIM(RTRIM(CxC_Documento)), '-', ''), ' ', '')
                    """
                    
                    df_pagos = pd.read_sql(pagos_query, engine)
                    
                    # Crear diccionario de pagos
                    dict_pagos = {}
                    for _, row in df_pagos.iterrows():
                        dict_pagos[row['folio_limpio']] = row['total_pagos']
                    
                    # Asignar pagos
                    df['folio_limpio'] = df['Vn_Folio'].astype(str).str.strip().str.replace('-', '').str.replace(' ', '')
                    df['total_pagos'] = df['folio_limpio'].map(dict_pagos).fillna(0)
                    
                    # Eliminar columna temporal
                    df = df.drop('folio_limpio', axis=1)
                else:
                    df['total_pagos'] = 0.0
            else:
                df['total_pagos'] = 0.0
        else:
            df['total_pagos'] = 0.0
        
        # Calcular saldos
        df['saldo_pendiente'] = df['ventas_netas'] - df['total_pagos']
        df['porcentaje_pagado'] = (df['total_pagos'] / df['ventas_netas'].replace(0, 1)) * 100
        
        # Limitar porcentaje a 100% máximo
        df['porcentaje_pagado'] = df['porcentaje_pagado'].clip(upper=100)
        
        logger.info(f"Registros finales para mostrar: {len(df)}")
        logger.info(f"Ventas brutas totales: {df['venta_bruta'].sum():,.2f}")
        logger.info(f"Devoluciones totales: {df['venta_devolucion'].sum():,.2f}")
        logger.info(f"Ventas netas totales: {df['ventas_netas'].sum():,.2f}")
        logger.info(f"Pagos totales: {df['total_pagos'].sum():,.2f}")
        
        return df

    except Exception as e:
        logger.error(f"Error en ejecutar_consulta_ventas_pagos: {str(e)}", exc_info=True)
        return pd.DataFrame()

    
def obtener_vendedores(fecha_inicio, fecha_fin):
    df = ejecutar_consulta_ventas_pagos(fecha_inicio, fecha_fin)
    if not df.empty and 'vendedor' in df.columns:
        return [{'label': v, 'value': v} for v in sorted(df['vendedor'].dropna().unique())]
    return []

# Inicializar la aplicación Dash
def init_dash_ventas_pagos_app(flask_app):
    app = Dash(
        __name__,
        server=flask_app,
        url_base_pathname='/ventas_pagos/',
        external_stylesheets=[
            dbc.themes.BOOTSTRAP,
            dbc.icons.FONT_AWESOME,
            'https://fonts.googleapis.com/css2?family=Roboto:wght@300;400;500;700&display=swap'
        ],
        suppress_callback_exceptions=True,
        title="Control de Ventas y Pagos"        
    )

    # Configurar caché
    cache = Cache(app.server, config={
        'CACHE_TYPE': 'filesystem',
        'CACHE_DIR': 'cache-directory',
        'CACHE_DEFAULT_TIMEOUT': 86400
    })

    # Obtener rangos de fecha
    min_fecha, max_fecha = obtener_rango_fechas()
    start_date, end_date = obtener_rango_mes_actual()

    # Layout de la aplicación
    app.layout = dbc.Container([
        # Encabezado
        dbc.Row([
            dbc.Col(
                html.H1(
                    "Control de Ventas, Pagos y Saldos", 
                    className="text-center my-4",
                    style={'color': '#2c3e50', 'fontWeight': 'bold'}
                ), 
                width=12
            )
        ]),
        
        # Filtros
        dbc.Card([
            dbc.CardBody([
                dbc.Row([
                    dbc.Col([
                        html.Label("Rango de Fechas", className="form-label"),
                        dcc.DatePickerRange(
                            id='rango-fechas',
                            min_date_allowed=min_fecha,
                            max_date_allowed=max_fecha,
                            start_date=start_date,
                            end_date=end_date,
                            display_format='YYYY-MM-DD',
                            className="w-100"
                        )
                    ], md=4),
                    
                    dbc.Col([
                        html.Label("Vendedor", className="form-label"),
                        dcc.Dropdown(
                            id='dropdown-vendedores', 
                            options=[], 
                            placeholder="Todos los vendedores",
                            clearable=True,
                            searchable=True
                        )
                    ], md=4),
                    
                    dbc.Col([
                        html.Label("Acciones", className="form-label", style={'opacity': '0'}),
                        dbc.ButtonGroup([
                            dbc.Button(
                                [html.I(className="fas fa-filter me-2"), "Aplicar Filtros"],
                                id="btn-aplicar", 
                                color="primary",
                                className="me-2"
                            ),
                            dbc.Button(
                                [html.I(className="fas fa-undo me-2"), "Restablecer"],
                                id="btn-reset", 
                                color="secondary"
                            )
                        ], style={'width': '100%'})
                    ], md=4)
                ])
            ])
        ], className="mb-4 shadow", style=CUSTOM_STYLES['card']),
        
        # PRIMERA FILA DE KPIs - VENTAS
        dbc.Row([
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-chart-line fa-2x me-3", style={'color': CUSTOM_STYLES['positive']['color']}),
                        html.Div([
                            html.H5("Ventas Brutas", className="card-title"),
                            html.H3(id='ventas-brutas', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-exchange-alt fa-2x me-3", style={'color': CUSTOM_STYLES['negative']['color']}),
                        html.Div([
                            html.H5("Devoluciones", className="card-title"),
                            html.H3(id='total-devoluciones', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-dollar-sign fa-2x me-3", style={'color': CUSTOM_STYLES['positive']['color']}),
                        html.Div([
                            html.H5("Ventas Netas", className="card-title"),
                            html.H3(id='total-ventas', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-percentage fa-2x me-3", style={'color': CUSTOM_STYLES['positive']['color']}),
                        html.Div([
                            html.H5("Rentabilidad", className="card-title"),
                            html.H3(id='rentabilidad', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3)
        ], className="mb-4"),
        
        # SEGUNDA FILA DE KPIs - PAGOS
        dbc.Row([
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-money-bill-wave fa-2x me-3", style={'color': CUSTOM_STYLES['positive']['color']}),
                        html.Div([
                            html.H5("Pagos Recibidos", className="card-title"),
                            html.H3(id='total-pagos', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-file-invoice-dollar fa-2x me-3", style={'color': CUSTOM_STYLES['neutral']['color']}),
                        html.Div([
                            html.H5("Saldo Pendiente", className="card-title"),
                            html.H3(id='saldo-pendiente', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-percentage fa-2x me-3", style={'color': CUSTOM_STYLES['positive']['color']}),
                        html.Div([
                            html.H5("% Pagado", className="card-title"),
                            html.H3(id='porcentaje-pagado', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-bullseye fa-2x me-3", style={'color': CUSTOM_STYLES['neutral']['color']}),
                        html.Div([
                            html.H5("% Meta", className="card-title"),
                            html.H3(id='meta-completada', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3)
        ], className="mb-4"),
        
        # Gráficos principales
        dbc.Row([
            dbc.Col(dbc.Card([
                dbc.CardHeader("Índice de Cobranza por Vendedor", className="fw-bold"),
                dbc.CardBody(dcc.Graph(id='grafico-ventas-pastel'))
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=6),
            
            dbc.Col(dbc.Card([
                dbc.CardHeader("Estado de Cobranza", className="fw-bold"),
                dbc.CardBody(dcc.Graph(id='grafico-cobranza'))
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=6)
        ], className="mb-4"),
        
        # Tabla de detalle CON BOTÓN DE DESCARGA
        dbc.Row([
            dbc.Col(dbc.Card([
                dbc.CardHeader([
                    html.Div([
                        html.Span("Detalle de Ventas y Pagos", className="fw-bold me-3"),
                        dbc.Button(
                            [html.I(className="fas fa-file-excel me-2"), "Descargar Excel"],
                            id="btn-descargar-excel",
                            color="success",
                            size="sm",
                            className="float-end"
                        )
                    ], className="d-flex justify-content-between align-items-center")
                ], className="fw-bold"),
                dbc.CardBody([
                    dash_table.DataTable(
                        id='tabla-detalle',
                        columns=[
                            {'name': 'Vendedor', 'id': 'vendedor'},
                            {'name': 'Fecha', 'id': 'vn_fecha', 'type': 'datetime', 'format': {'specifier': '%Y-%m-%d'}},
                            {'name': 'Folio', 'id': 'Vn_Folio'},
                            {'name': 'Venta Bruta', 'id': 'venta_bruta', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_prefix="$")},
                            {'name': 'Devoluciones', 'id': 'venta_devolucion', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_prefix="$")},
                            {'name': 'Ventas Netas', 'id': 'ventas_netas', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_prefix="$")},
                            {'name': 'Pagos', 'id': 'total_pagos', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_prefix="$")},
                            {'name': 'Saldo Pendiente', 'id': 'saldo_pendiente', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_prefix="$")},
                            {'name': '% Pagado', 'id': 'porcentaje_pagado', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_suffix="%")}
                        ],
                        style_table={'overflowX': 'auto'},
                        style_cell={
                            'textAlign': 'left',
                            'padding': '8px',
                            'fontFamily': 'Roboto, sans-serif'
                        },
                        style_header={
                            'backgroundColor': '#f8f9fa',
                            'fontWeight': 'bold',
                            'border': 'none'
                        },
                        style_data_conditional=[
                            {
                                'if': {'column_id': 'saldo_pendiente', 'filter_query': '{saldo_pendiente} > 0'},
                                'color': CUSTOM_STYLES['negative']['color']
                            },
                            {
                                'if': {'column_id': 'saldo_pendiente', 'filter_query': '{saldo_pendiente} <= 0'},
                                'color': CUSTOM_STYLES['positive']['color']
                            },
                            {
                                'if': {'column_id': 'porcentaje_pagado', 'filter_query': '{porcentaje_pagado} >= 100'},
                                'color': CUSTOM_STYLES['positive']['color']
                            },
                            {
                                'if': {'column_id': 'porcentaje_pagado', 'filter_query': '{porcentaje_pagado} < 100'},
                                'color': CUSTOM_STYLES['negative']['color']
                            }
                        ],
                        page_size=10,
                        sort_action='native',
                        filter_action='native'
                    )
                ])
            ], className="shadow", style=CUSTOM_STYLES['card']), width=12)
        ]),
        
        # Elementos para la descarga
        dcc.Download(id="descargar-excel"),
        
        # Loading
        dcc.Loading(
            id="loading",
            type="circle",
            children=html.Div(id="loading-output")
        ),
        
        # Almacenamiento de datos
        dcc.Store(id='store-datos-ventas-pagos')
    ], fluid=True, style={'fontFamily': 'Roboto, sans-serif'})

    # Callbacks actualizados
    @app.callback(
        Output('dropdown-vendedores', 'options'),
        [Input('rango-fechas', 'start_date'),
        Input('rango-fechas', 'end_date')]
    )
    def actualizar_dropdown_vendedores(start_date, end_date):
        return obtener_vendedores(start_date, end_date)

    @app.callback(
        [Output('store-datos-ventas-pagos', 'data'),
        Output('rango-fechas', 'start_date'),
        Output('rango-fechas', 'end_date'),
        Output('dropdown-vendedores', 'value')],
        [Input('btn-aplicar', 'n_clicks'),
        Input('btn-reset', 'n_clicks')],
        [State('rango-fechas', 'start_date'),
        State('rango-fechas', 'end_date'),
        State('dropdown-vendedores', 'value')]
    )
    def actualizar_datos(aplicar_clicks, reset_clicks, start_date, end_date, vendedor):
        ctx = callback_context
        if not ctx.triggered:
            raise exceptions.PreventUpdate
        
        trigger = ctx.triggered[0]['prop_id'].split('.')[0]
        
        if trigger == 'btn-reset':
            start_date, end_date = obtener_rango_mes_actual()
            vendedor = None
            logger.info("Filtros restablecidos")
        
        logger.info(f"Ejecutando consulta con fechas: {start_date} a {end_date}, vendedor: {vendedor}")
        
        df = ejecutar_consulta_ventas_pagos(start_date, end_date, vendedor)
        
        if df.empty:
            logger.warning("Consulta retornó dataframe vacío")
            return {}, start_date, end_date, vendedor
        
        logger.info(f"Datos cargados exitosamente: {len(df)} registros")
        return df.to_dict('records'), start_date, end_date, vendedor

    @app.callback(
        Output('grafico-ventas-pastel', 'figure'),
        [Input('store-datos-ventas-pagos', 'data')]
    )
    def actualizar_grafico_indice_cobranza(data):
        if not data:
            return go.Figure(layout={'title': 'No hay datos disponibles'})
        
        df = pd.DataFrame(data)
        
        if df.empty:
            return go.Figure(layout={'title': 'No hay datos disponibles'})
        
        # Verificar columnas requeridas
        if 'vendedor' not in df.columns or 'ventas_netas' not in df.columns or 'total_pagos' not in df.columns:
            return go.Figure(layout={'title': 'Datos incompletos para el gráfico'})
        
        # Agrupar por vendedor y calcular índice de cobranza
        df_agrupado = df.groupby('vendedor').agg({
            'ventas_netas': 'sum',
            'total_pagos': 'sum'
        }).reset_index()
        
        # Calcular índice de cobranza (%)
        df_agrupado['indice_cobranza'] = (df_agrupado['total_pagos'] / df_agrupado['ventas_netas'].replace(0, 1)) * 100
        
        # Limitar a 100% como máximo
        df_agrupado['indice_cobranza'] = df_agrupado['indice_cobranza'].clip(upper=100)
        
        # Ordenar por índice de cobranza ascendente (mejor visualización)
        df_agrupado = df_agrupado.sort_values('indice_cobranza', ascending=True)
        
        # Crear figura de barras
        fig = go.Figure()
        
        # Agregar barras con colores según el índice
        colors = []
        for valor in df_agrupado['indice_cobranza']:
            if valor >= 80:
                colors.append(CUSTOM_STYLES['positive']['color'])  # Verde para buen cobro
            elif valor >= 50:
                colors.append('#ffc107')  # Amarillo para cobro regular
            else:
                colors.append(CUSTOM_STYLES['negative']['color'])  # Rojo para mal cobro
        
        fig.add_trace(go.Bar(
            x=df_agrupado['indice_cobranza'],
            y=df_agrupado['vendedor'],
            orientation='h',
            marker_color=colors,
            text=df_agrupado['indice_cobranza'].round(1).astype(str) + '%',
            textposition='outside',
            hovertemplate=(
                '<b>%{y}</b><br>' +
                'Índice de Cobranza: %{x:.1f}%<br>' +
                'Ventas Netas: $%{customdata[0]:,.2f}<br>' +
                'Pagos Recibidos: $%{customdata[1]:,.2f}<br>' +
                '<extra></extra>'
            ),
            customdata=df_agrupado[['ventas_netas', 'total_pagos']]
        ))
        
        fig.update_layout(
            title='Índice de Cobranza por Vendedor',
            xaxis_title='Índice de Cobranza (%)',
            yaxis_title='Vendedor',
            margin=dict(l=20, r=20, t=60, b=20),
            height=500,
            xaxis=dict(
                range=[0, 105],  # Asegurar espacio para el texto
                tickformat='.0f%',
                ticksuffix='%'
            ),
            showlegend=False
        )
        
        return fig

    @app.callback(
        [Output('ventas-brutas', 'children'),
        Output('total-devoluciones', 'children'),
        Output('total-ventas', 'children'),
        Output('rentabilidad', 'children'),
        Output('total-pagos', 'children'),
        Output('saldo-pendiente', 'children'),
        Output('porcentaje-pagado', 'children'),
        Output('meta-completada', 'children'),
        Output('tabla-detalle', 'data')],
        [Input('store-datos-ventas-pagos', 'data')],
        [State('dropdown-vendedores', 'value')]
    )
    def actualizar_kpis(data, vendedor):
        defaults = (
            formatear_moneda(0),
            formatear_moneda(0),
            formatear_moneda(0),
            "0%",
            formatear_moneda(0),
            formatear_moneda(0),
            "0%",
            "0%",
            []
        )
        
        if not data:
            return defaults
        
        try:
            df = pd.DataFrame(data)
            
            # Verificar columnas requeridas
            required_cols = {
                'venta_bruta', 'venta_devolucion', 'ventas_netas', 'util_bruta',
                'total_pagos', 'saldo_pendiente', 'porcentaje_pagado', 'meta'
            }
            if not required_cols.issubset(df.columns):
                missing = required_cols - set(df.columns)
                logger.error(f"Columnas faltantes: {missing}")
                return defaults
            
            # Calcular métricas
            ventas_brutas = df['venta_bruta'].sum()
            total_devoluciones = df['venta_devolucion'].sum()
            ventas_netas = df['ventas_netas'].sum()
            total_pagos = df['total_pagos'].sum()
            saldo_pendiente = df['saldo_pendiente'].sum()
            porcentaje_pagado = (total_pagos / ventas_netas * 100) if ventas_netas > 0 else 0
            
            # Calcular rentabilidad
            util_bruta = df['util_bruta'].sum()
            rentabilidad = (util_bruta / ventas_netas * 100) if ventas_netas > 0 else 0
            
            # Calcular % de meta
            meta = META_DEFAULT
            if vendedor and not df.empty and 'meta' in df.columns:
                try:
                    meta_val = df['meta'].iloc[0]
                    if pd.notna(meta_val) and meta_val != 0:
                        meta = float(meta_val)
                except (ValueError, TypeError) as e:
                    logger.error(f"Error al procesar meta: {e}")
            
            porcentaje_meta = (ventas_netas / meta * 100) if meta > 0 else 0
            
            return (
                formatear_moneda(ventas_brutas),
                formatear_moneda(total_devoluciones),
                formatear_moneda(ventas_netas),
                formatear_porcentaje(rentabilidad),
                formatear_moneda(total_pagos),
                formatear_moneda(saldo_pendiente),
                formatear_porcentaje(porcentaje_pagado),
                formatear_porcentaje(porcentaje_meta),
                df.to_dict('records')
            )
            
        except Exception as e:
            logger.error(f"Error en actualizar_kpis: {str(e)}", exc_info=True)
            return defaults


    @app.callback(
        Output('grafico-cobranza', 'figure'),
        [Input('store-datos-ventas-pagos', 'data')]
    )
    def actualizar_grafico_cobranza(data):
        if not data:
            return go.Figure(layout={'title': 'No hay datos disponibles'})
        
        df = pd.DataFrame(data)
        
        if df.empty:
            return go.Figure(layout={'title': 'No hay datos disponibles'})
        
        # Agrupar por estado de cobranza
        df_cobranza = df.groupby('vendedor').agg({
            'ventas_netas': 'sum',
            'total_pagos': 'sum',
            'saldo_pendiente': 'sum'
        }).reset_index()
        
        # Ordenar por ventas netas
        df_cobranza = df_cobranza.sort_values('ventas_netas', ascending=False).head(10)
        
        # Crear gráfico de barras
        fig = go.Figure()
        
        fig.add_trace(go.Bar(
            x=df_cobranza['vendedor'],
            y=df_cobranza['ventas_netas'],
            name='Ventas Netas',
            marker_color=CUSTOM_STYLES['positive']['color']
        ))
        
        fig.add_trace(go.Bar(
            x=df_cobranza['vendedor'],
            y=df_cobranza['total_pagos'],
            name='Pagos Recibidos',
            marker_color='#007bff'
        ))
        
        fig.add_trace(go.Bar(
            x=df_cobranza['vendedor'],
            y=df_cobranza['saldo_pendiente'],
            name='Saldo Pendiente',
            marker_color=CUSTOM_STYLES['negative']['color']
        ))
        
        fig.update_layout(
            title='Estado de Cobranza por Vendedor',
            barmode='group',
            xaxis_title='Vendedor',
            yaxis_title='Importe ($)',
            margin=dict(l=20, r=20, t=60, b=100),
            legend=dict(
                orientation="h",
                yanchor="bottom",
                y=1.02,
                xanchor="center",
                x=0.5
            ),
            height=500
        )
        
        return fig
    
    # Callback para generar y descargar el archivo Excel
    @app.callback(
        Output('descargar-excel', 'data'),
        Input('btn-descargar-excel', 'n_clicks'),
        State('store-datos-ventas-pagos', 'data'),
        State('rango-fechas', 'start_date'),
        State('rango-fechas', 'end_date'),
        State('dropdown-vendedores', 'value'),
        prevent_initial_call=True
    )
    def generar_y_descargar_excel(n_clicks, data, start_date, end_date, vendedor):
        if not data or n_clicks is None:
            raise exceptions.PreventUpdate
        
        try:
            # Crear DataFrame
            df = pd.DataFrame(data)
            
            if df.empty:
                logger.warning("No hay datos para exportar")
                raise exceptions.PreventUpdate
            
            # Formatear nombres de columnas para Excel
            column_mapping = {
                'vendedor': 'Vendedor',
                'vn_fecha': 'Fecha',
                'Vn_Folio': 'Folio',
                'venta_bruta': 'Venta Bruta',
                'venta_devolucion': 'Devoluciones',
                'ventas_netas': 'Ventas Netas',
                'total_pagos': 'Pagos Recibidos',
                'saldo_pendiente': 'Saldo Pendiente',
                'porcentaje_pagado': '% Pagado',
                'venta_productos': 'Venta Productos',
                'venta_servicios': 'Venta Servicios',
                'cantidad_vendida': 'Cantidad Vendida',
                'tickets': 'Tickets',
                'costo_ventas': 'Costo Ventas',
                'util_bruta': 'Utilidad Bruta',
                'rentabilidad': 'Rentabilidad %',
                'meta': 'Meta Vendedor'
            }
            
            # Renombrar columnas existentes
            df_excel = df.copy()
            for old_col, new_col in column_mapping.items():
                if old_col in df_excel.columns:
                    df_excel = df_excel.rename(columns={old_col: new_col})
            
            # Crear un buffer en memoria para el archivo Excel
            output = io.BytesIO()
            
            # Crear un writer de Excel
            with pd.ExcelWriter(output, engine='openpyxl') as writer:
                # Hoja principal con datos
                df_excel.to_excel(writer, sheet_name='Detalle Ventas', index=False)
                
                # Ajustar ancho de columnas
                worksheet = writer.sheets['Detalle Ventas']
                for column in worksheet.columns:
                    max_length = 0
                    column_letter = column[0].column_letter
                    for cell in column:
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except:
                            pass
                    adjusted_width = min(max_length + 2, 30)
                    worksheet.column_dimensions[column_letter].width = adjusted_width
                
                # Hoja de resumen
                if len(df_excel) > 0 and 'Vendedor' in df_excel.columns:
                    resumen_vendedor = df_excel.groupby('Vendedor').agg({
                        'Ventas Netas': 'sum',
                        'Pagos Recibidos': 'sum',
                        'Saldo Pendiente': 'sum'
                    }).reset_index()
                    
                    # Calcular porcentaje pagado a nivel vendedor
                    resumen_vendedor['% Pagado'] = (resumen_vendedor['Pagos Recibidos'] / resumen_vendedor['Ventas Netas'] * 100).round(2)
                    
                    resumen_vendedor.to_excel(writer, sheet_name='Resumen por Vendedor', index=False)
                    
                    # Ajustar ancho de columnas en hoja de resumen
                    worksheet_resumen = writer.sheets['Resumen por Vendedor']
                    for column in worksheet_resumen.columns:
                        max_length = 0
                        column_letter = column[0].column_letter
                        for cell in column:
                            try:
                                if len(str(cell.value)) > max_length:
                                    max_length = len(str(cell.value))
                            except:
                                pass
                        adjusted_width = min(max_length + 2, 30)
                        worksheet_resumen.column_dimensions[column_letter].width = adjusted_width
                
                # Hoja de metadatos
                metadata_df = pd.DataFrame({
                    'Parámetro': ['Fecha Inicio', 'Fecha Fin', 'Vendedor Filtrado', 'Total Registros', 'Fecha Generación'],
                    'Valor': [
                        start_date, 
                        end_date, 
                        vendedor or 'Todos', 
                        len(df_excel), 
                        datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    ]
                })
                metadata_df.to_excel(writer, sheet_name='Metadatos', index=False)
            
            # Preparar el archivo para descarga
            excel_data = output.getvalue()
            
            # Crear nombre de archivo
            filename = f"detalle_ventas_pagos_{start_date}_a_{end_date}"
            if vendedor:
                # Limpiar nombre del vendedor para el archivo
                vendedor_limpio = vendedor.replace(' ', '_').replace('/', '_').replace('\\', '_')
                filename += f"_{vendedor_limpio}"
            filename += ".xlsx"
            
            logger.info(f"Archivo Excel generado: {filename} con {len(df)} registros")
            
            # Retornar el archivo para descarga
            return dcc.send_bytes(
                excel_data,
                filename=filename
            )
            
        except Exception as e:
            logger.error(f"Error generando Excel: {str(e)}", exc_info=True)
            raise exceptions.PreventUpdate

    return app