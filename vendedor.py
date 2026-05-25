from dash import Dash, dcc, html, Input, Output, State, callback_context, exceptions, dash_table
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
from dash_table.Format import Format, Scheme, Symbol

# Configuración de logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def init_dash_ventas_app(flask_app):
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
            query = "SELECT MIN(vn_Fecha) AS min_fecha, MAX(vn_Fecha) AS max_fecha FROM venta"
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

    # ✅ FUNCIÓN PRINCIPAL CORREGIDA CON SUCURSAL
    def ejecutar_consulta_ventas(fecha_inicio, fecha_fin, vendedor=None, sucursal=None, esquema_precio=None):
        try:
            fecha_inicio_sql = pd.to_datetime(fecha_inicio).strftime('%Y%m%d')
            fecha_fin_sql = pd.to_datetime(fecha_fin).strftime('%Y%m%d')

            # Lista única de parámetros
            params = [fecha_inicio_sql, fecha_fin_sql]
            
            # Construir filtros dinámicamente
            filtro_vendedor = ""
            if vendedor:
                filtro_vendedor = "AND ve.Vn_Descripcion = ?"
                params.append(vendedor)
            
            filtro_sucursal = ""
            if sucursal:
                filtro_sucursal = "AND v.Sc_Cve_Sucursal = ?"
                params.append(sucursal)
            
            filtro_esquema = ""
            if esquema_precio:
                filtro_esquema = "AND c.Cl_Esquema_Precio = ?"
                params.append(esquema_precio)

            # Consulta de ventas
            ventas_query = f"""
                SELECT 
                    v.Vn_Cve_Vendedor,
                    ve.Vn_Descripcion AS vendedor,
                    v.vn_fecha,
                    SUM(CASE WHEN v.Vn_Unidad_Costo <> 'SR' THEN v.Vn_Precio_Neto_Importe ELSE 0 END) AS venta_productos,
                    SUM(CASE WHEN v.Vn_Unidad_Costo = 'SR' THEN v.Vn_Precio_Neto_Importe ELSE 0 END) AS venta_servicios,
                    SUM(v.Vn_Precio_Neto_Importe) AS venta_bruta,
                    SUM(v.Vn_Cantidad_Control_1) AS cantidad_vendida,
                    COUNT(DISTINCT v.Vn_Folio) AS tickets,
                    SUM(v.Vn_costo_Importe) AS costo_ventas,
                    SUM(v.Vn_costo_Importe * (1 + v.Vn_Impuesto_Factor)) AS costo_impuesto,
                    ve.Vn_UserDef_3 AS meta,
                    0 AS venta_devolucion,
                    0 AS costo_devolucion,
                    0 AS costo_devolucion_impuesto,
                    'VENTA' AS tipo_registro
                FROM venta v
                JOIN vendedor ve ON ve.vn_cve_vendedor = v.vn_cve_vendedor
                LEFT JOIN cliente c ON c.Cl_Cve_Cliente = v.Cl_Cve_Cliente
                WHERE v.Es_Cve_Estado <> 'CA'
                AND v.vn_fecha BETWEEN ? AND ?
                {filtro_vendedor}
                {filtro_sucursal}
                {filtro_esquema}
                GROUP BY v.Vn_Cve_Vendedor, ve.Vn_Descripcion, v.vn_fecha, ve.Vn_UserDef_3
            """
            
            # Para devoluciones, necesitamos parámetros adicionales para el EXISTS
            params_devoluciones = params.copy()
            # Agregar fecha1, fecha2 para el EXISTS
            params_devoluciones.extend([fecha_inicio_sql, fecha_fin_sql])
            # Si hay sucursal, agregar al final para el filtro en EXISTS
            if sucursal:
                params_devoluciones.append(sucursal)
            
            # Construir filtro de sucursal para el EXISTS (con alias corregido)
            filtro_sucursal_exists = ""
            if sucursal:
                filtro_sucursal_exists = "AND v.Sc_Cve_Sucursal = ?"
            
            devoluciones_query = f"""
                SELECT 
                    dc.Vn_Cve_Vendedor,
                    ve.Vn_Descripcion AS vendedor,
                    dc.Dc_Fecha AS vn_fecha,
                    0 AS venta_productos,
                    0 AS venta_servicios,
                    0 AS venta_bruta,
                    0 AS cantidad_vendida,
                    0 AS tickets,
                    0 AS costo_ventas,
                    0 AS costo_impuesto,
                    ve.Vn_UserDef_3 AS meta,
                    SUM(dc.dc_precio_neto_importe) AS venta_devolucion,
                    SUM(dc.Dc_Costo_Importe) AS costo_devolucion,
                    SUM(dc.Dc_Costo_Importe * (1 + dc.Dc_Impuesto_Factor)) AS costo_devolucion_impuesto,
                    'DEVOLUCION' AS tipo_registro
                FROM devolucion_cliente dc
                JOIN vendedor ve ON ve.vn_cve_vendedor = dc.Vn_Cve_Vendedor
                LEFT JOIN cliente c ON c.Cl_Cve_Cliente = dc.Cl_Cve_Cliente
                WHERE dc.Es_Cve_Estado <> 'CA'
                AND dc.Dc_Fecha BETWEEN ? AND ?
                {filtro_vendedor}
                {filtro_esquema}
                AND EXISTS (
                    SELECT 1 
                    FROM venta v 
                    WHERE v.Vn_Folio = dc.Dc_Documento
                    AND v.Vn_Fecha BETWEEN ? AND ?
                    {filtro_sucursal_exists}
                )
                GROUP BY dc.Vn_Cve_Vendedor, ve.Vn_Descripcion, dc.Dc_Fecha, ve.Vn_UserDef_3
            """
            
            # Construir consulta completa
            query = ventas_query + " UNION ALL " + devoluciones_query
            
            # Combinar todos los parámetros
            todos_params = params + params_devoluciones
            
            # Ejecutar consulta
            df = pd.read_sql(query, engine, params=tuple(todos_params))
            
            if df.empty:
                return pd.DataFrame()
            
            # Agrupar por vendedor y fecha para consolidar ventas y devoluciones
            df_consolidado = df.groupby(['Vn_Cve_Vendedor', 'vendedor', 'vn_fecha', 'meta']).agg({
                'venta_productos': 'sum',
                'venta_servicios': 'sum',
                'venta_bruta': 'sum',
                'cantidad_vendida': 'sum',
                'tickets': 'sum',
                'costo_ventas': 'sum',
                'costo_impuesto': 'sum',
                'venta_devolucion': 'sum',
                'costo_devolucion': 'sum',
                'costo_devolucion_impuesto': 'sum'
            }).reset_index()
            
            # Calcular métricas adicionales
            df_consolidado['ventas_netas'] = df_consolidado['venta_bruta'] - df_consolidado['venta_devolucion']
            df_consolidado['costo_impuesto_total'] = df_consolidado['costo_impuesto'] - df_consolidado['costo_devolucion_impuesto']
            df_consolidado['util_bruta'] = df_consolidado['ventas_netas'] - (df_consolidado['costo_ventas'] - df_consolidado['costo_devolucion'])
            df_consolidado['rentabilidad'] = (df_consolidado['util_bruta'] / df_consolidado['ventas_netas'].replace(0, 1)) * 100
            df_consolidado['ticket_promedio'] = df_consolidado['ventas_netas'] / df_consolidado['tickets'].replace(0, 1)
            df_consolidado['porcentaje_meta'] = (df_consolidado['ventas_netas'] / df_consolidado['meta'].replace(0, 1)) * 100
            
            return df_consolidado

        except Exception as e:
            logger.error(f"Error en ejecutar_consulta_ventas: {str(e)}", exc_info=True)
            return pd.DataFrame()

    def obtener_vendedores(fecha_inicio, fecha_fin, sucursal=None, esquema_precio=None):
        df = ejecutar_consulta_ventas(fecha_inicio, fecha_fin, sucursal=sucursal, esquema_precio=esquema_precio)
        if not df.empty and 'vendedor' in df.columns:
            return [{'label': v, 'value': v} for v in sorted(df['vendedor'].dropna().unique())]
        return []

    # ✅ NUEVA FUNCIÓN PARA OBTENER SUCURSALES
    def obtener_sucursales():
        try:
            query = """
                SELECT DISTINCT Sc_Cve_Sucursal 
                FROM venta 
                WHERE Sc_Cve_Sucursal IS NOT NULL
                AND Sc_Cve_Sucursal != ''
                ORDER BY Sc_Cve_Sucursal
            """
            df = pd.read_sql(query, engine)
            if df.empty:
                return []
            return [{'label': f"Sucursal {str(x)}", 'value': x} for x in df['Sc_Cve_Sucursal']]
        except Exception as e:
            logger.error(f"Error cargando sucursales: {e}")
            return []
    def obtener_esquemas_precio():
        """Obtiene los esquemas de precio disponibles"""
        try:
            query = """
                SELECT DISTINCT Cl_Esquema_Precio 
                FROM cliente 
                WHERE Cl_Esquema_Precio IS NOT NULL 
                ORDER BY Cl_Esquema_Precio
            """
            df = pd.read_sql(query, engine)
            if df.empty:
                return []
            return [{'label': str(x), 'value': x} for x in df['Cl_Esquema_Precio']]
        except Exception as e:
            logger.error(f"Error cargando esquemas de precio: {e}")
            return []

    # Inicializar la aplicación Dash
    dash_app = Dash(
        __name__,
        server=flask_app,
        url_base_pathname='/bi/ventas/',
        external_stylesheets=[
            dbc.themes.BOOTSTRAP,
            dbc.icons.FONT_AWESOME,
            'https://fonts.googleapis.com/css2?family=Roboto:wght@300;400;500;700&display=swap'
        ],
        suppress_callback_exceptions=True
    )

    # Configurar caché
    cache = Cache(dash_app.server, config={
        'CACHE_TYPE': 'filesystem',
        'CACHE_DIR': 'cache-directory',
        'CACHE_DEFAULT_TIMEOUT': 86400
    })

    # Obtener rangos de fecha
    min_fecha, max_fecha = obtener_rango_fechas()
    start_date, end_date = obtener_rango_mes_actual()

    # Layout de la aplicación
    dash_app.layout = dbc.Container([
        # Encabezado
        dbc.Row([
            dbc.Col(
                html.H1(
                    "Control de Vendedores", 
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
                    ], md=2),
                    
                    dbc.Col([
                        html.Label("Vendedor", className="form-label"),
                        dcc.Dropdown(
                            id='dropdown-vendedores', 
                            options=[], 
                            placeholder="Todos los vendedores",
                            clearable=True,
                            searchable=True
                        )
                    ], md=2),
                                        # ✅ NUEVO DROPDOWN ESQUEMA DE PRECIO
                    dbc.Col([
                        html.Label("Esquema de Precio", className="form-label"),
                        dcc.Dropdown(
                            id='dropdown-esquema-precio',
                            options=[],
                            placeholder="Todos los esquemas",
                            clearable=True,
                            searchable=True
                        )
                    ], md=2),
                    # ✅ NUEVO DROPDOWN SUCURSAL
                    dbc.Col([
                        html.Label("Sucursal", className="form-label"),
                        dcc.Dropdown(
                            id='dropdown-sucursal',
                            options=[],
                            placeholder="Todas las sucursales",
                            clearable=True,
                            searchable=True
                        )
                    ], md=2),
                    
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
        
        # KPIs - Primera fila
        dbc.Row([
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
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-bullseye fa-2x me-3", style={'color': CUSTOM_STYLES['neutral']['color']}),
                        html.Div([
                            html.H5("Meta", className="card-title"),
                            html.H3(id='meta-completada', className="card-text", style=CUSTOM_STYLES['kpi']),
                            html.Small(id='texto-meta', className="text-muted")
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-receipt fa-2x me-3", style={'color': CUSTOM_STYLES['neutral']['color']}),
                        html.Div([
                            html.H5("Ticket Promedio", className="card-title"),
                            html.H3(id='ticket-promedio', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3)
        ], className="mb-4"),
        
        # Segunda fila de KPIs
        dbc.Row([
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-exchange-alt fa-2x me-3", style={'color': CUSTOM_STYLES['negative']['color']}),
                        html.Div([
                            html.H5("Devoluciones", className="card-title"),
                            html.H3(id='total-devoluciones', className="card-text", style=CUSTOM_STYLES['kpi']),
                            html.A(
                                "Ver detalles", 
                                id='link-devoluciones', 
                                href="/bi/desven/", 
                                className="text-decoration-none"
                            )
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-boxes fa-2x me-3", style={'color': CUSTOM_STYLES['neutral']['color']}),
                        html.Div([
                            html.H5("Productos Vendidos", className="card-title"),
                            html.H3(id='total-productos', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-ticket-alt fa-2x me-3", style={'color': CUSTOM_STYLES['neutral']['color']}),
                        html.Div([
                            html.H5("Tickets", className="card-title"),
                            html.H3(id='total-tickets', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3),
            
            # ✅ NUEVO KPI: Costo con Impuesto
            dbc.Col(dbc.Card([
                dbc.CardBody([
                    html.Div([
                        html.I(className="fas fa-file-invoice-dollar fa-2x me-3", style={'color': '#17a2b8'}),
                        html.Div([
                            html.H5("Costo con Impuesto", className="card-title"),
                            html.H3(id='costo-impuesto', className="card-text", style=CUSTOM_STYLES['kpi'])
                        ])
                    ], className="d-flex align-items-center")
                ])
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=3)
        ], className="mb-4"),
        
        # Gráficos principales
        dbc.Row([
            dbc.Col(dbc.Card([
                dbc.CardHeader("Distribución de Ventas", className="fw-bold"),
                dbc.CardBody(dcc.Graph(id='grafico-ventas-pastel'))
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=6),
            
            dbc.Col(dbc.Card([
                dbc.CardHeader("Avance de Meta", className="fw-bold"),
                dbc.CardBody(dcc.Graph(id='grafico-avance'))
            ], className="h-100 shadow", style=CUSTOM_STYLES['card']), md=6)
        ], className="mb-4"),
        
        # Tabla de detalle
        dbc.Row([
            dbc.Col(dbc.Card([
                dbc.CardHeader("Detalle de Ventas", className="fw-bold"),
                dbc.CardBody([
                    dash_table.DataTable(
                        id='tabla-detalle',
                        columns=[
                            {'name': 'Vendedor', 'id': 'vendedor'},
                            {'name': 'Ventas Netas', 'id': 'ventas_netas', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_prefix="$")},
                            {'name': 'Rentabilidad', 'id': 'rentabilidad', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_suffix="%")},
                            {'name': '% Meta', 'id': 'porcentaje_meta', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_suffix="%")},
                            {'name': 'Devoluciones', 'id': 'venta_devolucion', 'type': 'numeric', 
                            'format': Format(precision=2, scheme=Scheme.fixed, symbol=Symbol.yes, symbol_prefix="$")}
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
                                'if': {'column_id': 'rentabilidad', 'filter_query': '{rentabilidad} < 0'},
                                'color': CUSTOM_STYLES['negative']['color']
                            },
                            {
                                'if': {'column_id': 'rentabilidad', 'filter_query': '{rentabilidad} >= 0'},
                                'color': CUSTOM_STYLES['positive']['color']
                            },
                            {
                                'if': {'column_id': 'porcentaje_meta', 'filter_query': '{porcentaje_meta} >= 100'},
                                'color': CUSTOM_STYLES['positive']['color']
                            }
                        ],
                        page_size=10
                    )
                ])
            ], className="shadow", style=CUSTOM_STYLES['card']), width=12)
        ]),
        
        # Loading
        dcc.Loading(
            id="loading",
            type="circle",
            children=html.Div(id="loading-output")
        ),
        
        # Almacenamiento de datos
        dcc.Store(id='store-datos-ventas')
    ], fluid=True, style={'fontFamily': 'Roboto, sans-serif'})

    # ✅ CALLBACK PARA CARGAR SUCURSALES (sin dependencia de fechas)
    @dash_app.callback(
        Output('dropdown-sucursal', 'options'),
        Input('dropdown-sucursal', 'id'),
        prevent_initial_call=False
    )
    def cargar_sucursales(_):
        return obtener_sucursales()
    
    # ✅ CALLBACK PARA CARGAR ESQUEMAS DE PRECIO
    @dash_app.callback(
        Output('dropdown-esquema-precio', 'options'),
        Input('dropdown-esquema-precio', 'id'),
        prevent_initial_call=False
    )
    def cargar_esquemas_precio(_):
        return obtener_esquemas_precio()   

    # ✅ CALLBACK PARA CARGAR VENDEDORES (con sucursal)
    @dash_app.callback(
        Output('dropdown-vendedores', 'options'),
        [Input('rango-fechas', 'start_date'),
        Input('rango-fechas', 'end_date'),
        Input('dropdown-sucursal', 'value'),
        Input('dropdown-esquema-precio', 'value')]  # ✅ AGREGADO
    )
    def actualizar_dropdown_vendedores(start_date, end_date, sucursal, esquema_precio):  # ✅ AGREGADO parámetro
        if not start_date or not end_date:
            return []
        return obtener_vendedores(start_date, end_date, sucursal, esquema_precio)  # ✅ PASAR esquema_precio

    # ✅ CALLBACK PRINCIPAL MODIFICADO
    @dash_app.callback(
        [Output('store-datos-ventas', 'data'),
         Output('rango-fechas', 'start_date'),
         Output('rango-fechas', 'end_date'),
         Output('dropdown-vendedores', 'value'),
         Output('dropdown-sucursal', 'value'),
         Output('dropdown-esquema-precio', 'value')],
        [Input('btn-aplicar', 'n_clicks'),
         Input('btn-reset', 'n_clicks')],
        [State('rango-fechas', 'start_date'),
         State('rango-fechas', 'end_date'),
         State('dropdown-vendedores', 'value'),
         State('dropdown-sucursal', 'value'),
         State('dropdown-esquema-precio', 'value')] 
    )
    def actualizar_datos(aplicar_clicks, reset_clicks, start_date, end_date, vendedor, sucursal, esquema_precio):
        ctx = callback_context
        if not ctx.triggered:
            raise exceptions.PreventUpdate
        
        trigger = ctx.triggered[0]['prop_id'].split('.')[0]
        
        if trigger == 'btn-reset':
            start_date, end_date = obtener_rango_mes_actual()
            vendedor = None
            sucursal = None
            esquema_precio = None  # ✅ NUEVO
        df = ejecutar_consulta_ventas(start_date, end_date, vendedor, sucursal, esquema_precio)
        
        if df.empty:
            return {}, start_date, end_date, vendedor, sucursal, esquema_precio
        
        return df.to_dict('records'), start_date, end_date, vendedor, sucursal, esquema_precio

    # ✅ CALLBACK KPIs MODIFICADO
    @dash_app.callback(
        [Output('total-ventas', 'children'),
        Output('rentabilidad', 'children'),
        Output('meta-completada', 'children'),
        Output('ticket-promedio', 'children'),
        Output('total-devoluciones', 'children'),
        Output('total-productos', 'children'),
        Output('total-tickets', 'children'),
        Output('texto-meta', 'children'),
        Output('link-devoluciones', 'href'),
        Output('tabla-detalle', 'data'),
        Output('costo-impuesto', 'children')],
        [Input('store-datos-ventas', 'data')],
        [State('dropdown-vendedores', 'value')]
    )
    def actualizar_kpis(data, vendedor):
        defaults = (
            formatear_moneda(0), "0%", "0%", formatear_moneda(0),
            formatear_moneda(0), "0", "0", "Meta no disponible",
            "/bi/devoluciones", [], formatear_moneda(0)
        )
        
        if not data:
            return defaults
        
        try:
            df = pd.DataFrame(data)
            
            # Verificar columnas requeridas
            required_cols = {
                'ventas_netas', 'util_bruta', 'venta_devolucion',
                'cantidad_vendida', 'tickets', 'meta', 'costo_impuesto_total'
            }
            if not required_cols.issubset(df.columns):
                missing = required_cols - set(df.columns)
                logger.error(f"Columnas faltantes: {missing}")
                return defaults
            
            # Calcular métricas
            ventas_netas = df['ventas_netas'].sum()
            util_bruta = df['util_bruta'].sum()
            rentabilidad = (util_bruta / ventas_netas * 100) if ventas_netas > 0 else 0
            devoluciones = df['venta_devolucion'].sum()
            productos_vendidos = int(df['cantidad_vendida'].sum())
            tickets = int(df['tickets'].sum())
            ticket_promedio = (ventas_netas / tickets) if tickets > 0 else 0
            costo_impuesto = df['costo_impuesto_total'].sum()
            
            # Manejo de meta
            meta = META_DEFAULT
            texto_meta = "Meta general"
            if vendedor and not df.empty and 'meta' in df.columns:
                try:
                    meta = float(df['meta'].iloc[0])
                    texto_meta = f"Meta: {formatear_moneda(meta)}"
                except:
                    pass
            
            porcentaje_meta = (ventas_netas / meta * 100) if meta > 0 else 0
            
            # Preparar tabla
            df_tabla = df.copy()
            df_tabla['porcentaje_meta'] = (df_tabla['ventas_netas'] / df_tabla['meta'].replace(0, 1)) * 100
            
            # Link de devoluciones
            link = "/bi/devoluciones"
            if 'vn_fecha' in df.columns:
                link = f"/bi/devoluciones?start_date={min(df['vn_fecha'])}&end_date={max(df['vn_fecha'])}"
            
            return (
                formatear_moneda(ventas_netas),
                formatear_porcentaje(rentabilidad),
                formatear_porcentaje(porcentaje_meta),
                formatear_moneda(ticket_promedio),
                formatear_moneda(devoluciones),
                f"{productos_vendidos:,}",
                f"{tickets:,}",
                texto_meta,
                link,
                df_tabla.to_dict('records'),
                formatear_moneda(costo_impuesto)
            )
            
        except Exception as e:
            logger.error(f"Error en actualizar_kpis: {str(e)}", exc_info=True)
            return defaults

    # Gráfico de pastel
    @dash_app.callback(
        Output('grafico-ventas-pastel', 'figure'),
        [Input('store-datos-ventas', 'data')],
        [State('dropdown-vendedores', 'value')]
    )
    def actualizar_grafico_pastel(data, vendedor_seleccionado):
        if not data:
            return go.Figure(layout={'title': 'No hay datos disponibles'})
        
        df = pd.DataFrame(data)
        
        if df.empty:
            return go.Figure(layout={'title': 'No hay datos disponibles'})
        
        if 'vendedor' not in df.columns or 'ventas_netas' not in df.columns:
            return go.Figure(layout={'title': 'Datos incompletos para el gráfico'})
        
        ventas_por_vendedor = df.groupby('vendedor')['ventas_netas'].sum().reset_index()
        ventas_por_vendedor = ventas_por_vendedor.sort_values('ventas_netas', ascending=False).head(10)
        
        fig = go.Figure()
        
        fig.add_trace(go.Pie(
            labels=ventas_por_vendedor['vendedor'],
            values=ventas_por_vendedor['ventas_netas'],
            hole=0.3,
            marker_colors=px.colors.qualitative.Pastel,
            textinfo='percent+value',
            hoverinfo='label+percent+value+name',
            texttemplate='%{label}<br>%{value:$,.2f} (%{percent})',
            textposition='inside',
            insidetextorientation='radial'
        ))
        
        fig.update_layout(
            title='Distribución de Ventas por Vendedor',
            margin=dict(l=20, r=20, t=60, b=20),
            height=500,
            legend=dict(
                orientation="h",
                yanchor="bottom",
                y=-0.2,
                xanchor="center",
                x=0.5
            ),
            uniformtext=dict(minsize=10, mode='hide')
        )
        
        return fig

    # Gráfico de avance
    @dash_app.callback(
        Output('grafico-avance', 'figure'),
        [Input('store-datos-ventas', 'data')],
        [State('dropdown-vendedores', 'value')]
    )
    def actualizar_grafico_avance(data, vendedor):
        if not data:
            return go.Figure(layout={'title': 'No hay datos disponibles'})
        
        df = pd.DataFrame(data)
        
        if df.empty:
            return go.Figure(layout={'title': 'No hay datos disponibles'})
        
        ventas_netas = df['ventas_netas'].sum()
        
        meta = META_DEFAULT
        if vendedor and not df.empty and 'meta' in df.columns:
            try:
                meta_val = df['meta'].iloc[0]
                if pd.notna(meta_val):
                    meta = float(meta_val)
            except (ValueError, TypeError) as e:
                logger.error(f"Error al procesar meta: {e}")
        
        faltante = max(meta - ventas_netas, 0)
        porcentaje = min(100, (ventas_netas / meta * 100)) if meta > 0 else 0
        
        fig = go.Figure()
        
        fig.add_trace(go.Bar(
            y=['Avance'],
            x=[ventas_netas],
            name='Ventas Netas',
            orientation='h',
            marker_color=CUSTOM_STYLES['positive']['color'],
            text=[formatear_moneda(ventas_netas)],
            textposition='inside',
            hoverinfo='text',
            hovertext=f"Ventas Netas: {formatear_moneda(ventas_netas)}<br>{porcentaje:.1f}% de la meta"
        ))
        
        if faltante > 0:
            fig.add_trace(go.Bar(
                y=['Avance'],
                x=[faltante],
                name='Faltante',
                orientation='h',
                marker_color=CUSTOM_STYLES['neutral']['color'],
                text=[formatear_moneda(faltante)],
                textposition='inside',
                hoverinfo='text',
                hovertext=f"Faltante: {formatear_moneda(faltante)}"
            ))
        
        fig.update_layout(
            barmode='stack',
            title=f"Avance hacia la meta: {formatear_moneda(meta)}",
            showlegend=False,
            xaxis_title="Importe",
            yaxis_title="",
            margin=dict(l=20, r=20, t=40, b=20),
            plot_bgcolor='rgba(0,0,0,0)',
            paper_bgcolor='rgba(0,0,0,0)',
            height=300
        )
        
        fig.add_annotation(
            x=ventas_netas/2,
            y=0,
            text=f"{porcentaje:.1f}%",
            showarrow=False,
            font=dict(size=14, color="white")
        )
        
        return fig

    return dash_app