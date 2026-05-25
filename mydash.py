import dash
from dash import Dash, dcc, html, dash_table, Input, Output, State
import pandas as pd
import plotly.express as px
from datetime import datetime, timedelta
import dash_bootstrap_components as dbc
from flask_login import login_required, current_user
from sqlalchemy import create_engine
from flask import Blueprint, Flask, redirect, url_for
from flask_caching import Cache

def init_dash_app(flask_app):
    DATABASE_URI = "mssql+pyodbc://sa:S%40na%2As1@26.88.149.22/DB_SANFALIFE_SS?driver=ODBC+Driver+17+for+SQL+Server"
    engine = create_engine(DATABASE_URI,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
        pool_recycle=3600
    )

    # Función para ejecutar consultas SQL con filtros
    def ejecutar_consulta_filtrada(fecha_inicio=None, fecha_fin=None):
        query = """
        SELECT 
            p.Pr_Barras AS codigo_barras,
            p.Pr_Cve_Producto AS clave_producto,
            p.Pr_Descripcion AS producto,
            d.dp_descripcion AS departamento,
            m.mr_descripcion AS marca,
            c.Cl_Descripcion AS cliente,
            ve.Vn_Descripcion AS vendedor,
            v.vn_fecha AS fecha_venta,
            c.cl_esquema_precio as esquema,
            SUM(V.Vn_costo_Importe) as Costo_Venta,
            SUM(v.Vn_Cantidad_Control_1) AS cantidad_vendida,
            SUM(v.Vn_Precio_Neto_Importe) AS importe_ventas
        FROM venta v
        INNER JOIN producto p ON p.Pr_Cve_Producto = v.Pr_Cve_Producto
        INNER JOIN departamento d ON d.dp_cve_Departamento = p.dp_cve_Departamento
        INNER JOIN marca m ON m.mr_cve_marca = p.mr_cve_marca
        INNER JOIN cliente c ON c.Cl_Cve_Cliente = v.Cl_Cve_Cliente
        INNER JOIN vendedor ve on ve.vn_cve_vendedor = v.vn_cve_vendedor
        WHERE v.Es_Cve_Estado <> 'CA'
        """
        
        conditions = []
        if fecha_inicio and fecha_fin:
            # Convertir a formato de fecha SQL Server
            fecha_inicio_sql = pd.to_datetime(fecha_inicio).strftime('%Y-%d-%m')
            fecha_fin_sql = pd.to_datetime(fecha_fin).strftime('%Y-%d-%m')
            conditions.append(f"v.vn_fecha BETWEEN '{fecha_inicio_sql}' AND '{fecha_fin_sql}'")
        
        if conditions:
            query += " AND " + " AND ".join(conditions)
        
        query += """
        GROUP BY 
            p.Pr_Barras, p.Pr_Cve_Producto, p.Pr_Descripcion, ve.Vn_Descripcion,
            d.dp_descripcion, m.mr_descripcion, c.Cl_Descripcion, v.Vn_Cve_Vendedor, v.vn_fecha, c.cl_esquema_precio 
        """
        
        return pd.read_sql(query, engine)

    # Consulta SQL para obtener las fechas disponibles
    query_fechas = """
    SELECT DISTINCT vn_fecha
    FROM venta
    WHERE vn_fecha IS NOT NULL
    ORDER BY vn_fecha
    """
    df_fechas = pd.read_sql(query_fechas, engine)
    fechas_disponibles = df_fechas['vn_fecha'].tolist()
    min_fecha = min(fechas_disponibles)
    max_fecha = max(fechas_disponibles)

    # Crear la aplicación Dash con Bootstrap
    dash_app = Dash(
        __name__,
        server=flask_app,
        url_base_pathname='/bi/',
        external_stylesheets=[dbc.themes.BOOTSTRAP]
    )

    # Configurar caché
    cache = Cache(dash_app.server, config={
        'CACHE_TYPE': 'filesystem',
        'CACHE_DIR': 'cache-directory',
        'CACHE_DEFAULT_TIMEOUT': 86400
    })

    # Layout del dashboard
    dash_app.layout = dbc.Container([
        dbc.Row(dbc.Col(html.H1("Dashboard de Ventas", style={'color': 'white', 'textAlign': 'center', 'backgroundColor': '#007BFF', 'padding': '5px'}), className="mb-4")),

        dbc.Row([
            dbc.Col([
                html.Label("Vendedor", style={'fontWeight': 'bold', 'color': '#007BFF'}),
                dcc.Dropdown(
                    id='filtro-vendedor',
                    options=[],
                    multi=True,
                    style={
                        'backgroundColor': '#f8f9fa',
                        'border': '1px solid #007BFF',
                        'maxHeight': '90px',           # limita el alto del dropdown
                        'whiteSpace': 'normal',         # permite que el texto se acomode
                        'textOverflow': 'ellipsis',     # corta el texto si es muy largo
                    }
                ),
            ], width=3),
            dbc.Col([
                html.Label("Cliente", style={'fontWeight': 'bold', 'color': '#007BFF'}),
                dcc.Dropdown(
                    id='filtro-cliente',
                    options=[],
                    multi=True,
                    style={'backgroundColor': '#f8f9fa', 'border': '1px solid #007BFF'}
                ),
            ], width=3),
            dbc.Col([
                html.Label("Marca", style={'fontWeight': 'bold', 'color': '#007BFF'}),
                dcc.Dropdown(
                    id='filtro-marca',
                    options=[],
                    multi=True,
                    style={'backgroundColor': '#f8f9fa', 'border': '1px solid #007BFF'}
                ),
            ], width=2),
            dbc.Col([
                html.Label("Departamento", style={'fontWeight': 'bold', 'color': '#007BFF'}),
                dcc.Dropdown(
                    id='filtro-departamento',
                    options=[],
                    multi=True,
                    style={'backgroundColor': '#f8f9fa', 'border': '1px solid #007BFF'}
                ),
            ], width=2),
            dbc.Col([
                html.Label("Esquema de Precios", style={'fontWeight': 'bold', 'color': '#007BFF'}),
                dcc.Dropdown(
                    id='filtro-esquema-precios',
                    options=[],
                    multi=True,
                    style={'backgroundColor': '#f8f9fa', 'border': '1px solid #007BFF'}
                ),
            ], width=2),
            dbc.Col([
                html.Label("Rango de Fechas", style={'fontWeight': 'bold', 'color': '#007BFF'}),
                dcc.DatePickerRange(
                    id='filtro-fecha',
                    min_date_allowed=min_fecha,
                    max_date_allowed=max_fecha,
                    start_date=min_fecha,
                    end_date=max_fecha,
                    display_format='YYYY-MM-DD',
                    style={'backgroundColor': '#f8f9fa', 'border': '1px solid #007BFF'}
                ),
            ], width=4),
        ], className="mb-4"),

        dbc.Row([
            dbc.Col([
                html.Label("Buscar Producto (Nombre, Código de Barras o Clave)", style={'fontWeight': 'bold', 'color': '#007BFF'}),
                dcc.Input(
                    id='busqueda-producto',
                    type='text',
                    placeholder='Ingrese su búsqueda...',
                    style={'width': '100%', 'padding': '5px', 'border': '1px solid #007BFF', 'borderRadius': '5px'}
                ),
            ], width=6),
            dbc.Col([
                html.Button("Aplicar Filtros", id='btn-aplicar', 
                          style={'backgroundColor': '#007BFF', 'color': 'white', 
                                 'border': 'none', 'padding': '10px', 'borderRadius': '5px', 'marginTop': '25px'}),
            ], width=2),
        ], className="mb-4"),

        dbc.Row([
            dbc.Col(html.Div(id='total-ventas', style={'backgroundColor': '#28a745', 'color': 'white', 'padding': '10px', 'textAlign': 'center', 'borderRadius': '5px'}), width=4),
            dbc.Col(html.Div(id='total-costos', style={'backgroundColor': '#dc3545', 'color': 'white', 'padding': '10px', 'textAlign': 'center', 'borderRadius': '5px'}), width=4),
            dbc.Col(html.Div(id='margen-ganancia', style={'backgroundColor': '#ffc107', 'color': 'black', 'padding': '10px', 'textAlign': 'center', 'borderRadius': '5px'}), width=4),
        ], className="mb-4"),

        dbc.Row([
            dbc.Col([
                dash_table.DataTable(
                    id='tabla-ventas',
                    columns=[
                        {"name": "codigo_barras", "id": "codigo_barras"},
                        {"name": "producto", "id": "producto"},
                        {"name": "Costo_Venta", "id": "Costo_Venta"},
                        {"name": "cantidad_vendida", "id": "cantidad_vendida"},
                        {"name": "importe_ventas", "id": "importe_ventas"}
                    ],
                    page_size=10,
                    style_table={'height': '300px', 'overflowY': 'auto', 'border': '1px solid #007BFF'},
                    style_header={'backgroundColor': '#007BFF', 'color': 'white', 'fontWeight': 'bold'},
                    style_cell={'textAlign': 'left', 'padding': '5px'},
                ),
            ]),
        ], className="mb-4"),

        dbc.Row([
            dbc.Col(dcc.Graph(id='grafico-ventas-vendedor'), width=6),
            dbc.Col(dcc.Graph(id='grafico-ventas-marca'), width=6),
        ]),

        dbc.Row([
            dbc.Col(dcc.Graph(id='grafico-evolucion-ventas'), width=12),
        ]),

        dbc.Row([
            dbc.Col(html.Button("Exportar a CSV", id='btn-exportar', style={'backgroundColor': '#007BFF', 'color': 'white', 'border': 'none', 'padding': '10px', 'borderRadius': '5px'}), width=2),
        ], className="mb-4"),
    ], style={'backgroundColor': '#f8f9fa', 'padding': '20px'})

    # Callback para cargar opciones de filtros
    @dash_app.callback(
        [Output('filtro-vendedor', 'options'),
         Output('filtro-cliente', 'options'),
         Output('filtro-marca', 'options'),
         Output('filtro-departamento', 'options'),
         Output('filtro-esquema-precios', 'options')],
        [Input('filtro-fecha', 'start_date'),
         Input('filtro-fecha', 'end_date')]
    )
    @cache.memoize(timeout=3600)
    def cargar_opciones_filtros(start_date, end_date):
        # Convertir fechas a datetime
        start_date_dt = pd.to_datetime(start_date)
        end_date_dt = pd.to_datetime(end_date)
        
        df = ejecutar_consulta_filtrada(start_date_dt, end_date_dt)
        
        vendedores = [{'label': v, 'value': v} for v in df['vendedor'].unique()]
        clientes = [{'label': c, 'value': c} for c in df['cliente'].unique()]
        marcas = [{'label': m, 'value': m} for m in df['marca'].unique()]
        departamentos = [{'label': d, 'value': d} for d in df['departamento'].unique()]
        esquemas = [{'label': e, 'value': e} for e in df['esquema'].unique()]
        
        return vendedores, clientes, marcas, departamentos, esquemas

    # Callback principal modificado para responder al botón
    @dash_app.callback(
        [Output('tabla-ventas', 'data'),
         Output('grafico-ventas-vendedor', 'figure'),
         Output('grafico-ventas-marca', 'figure'),
         Output('grafico-evolucion-ventas', 'figure'),
         Output('total-ventas', 'children'),
         Output('total-costos', 'children'),
         Output('margen-ganancia', 'children')],
        [Input('btn-aplicar', 'n_clicks')],
        [State('filtro-vendedor', 'value'),
         State('filtro-cliente', 'value'),
         State('filtro-marca', 'value'),
         State('filtro-departamento', 'value'),
         State('filtro-esquema-precios', 'value'),
         State('filtro-fecha', 'start_date'),
         State('filtro-fecha', 'end_date'),
         State('busqueda-producto', 'value')]
    )
    def actualizar_dashboard(n_clicks, vendedor, cliente, marca, departamento, esquema_precios, start_date, end_date, busqueda_producto):
        if n_clicks is None:
            raise dash.exceptions.PreventUpdate
        
        # Convertir fechas a datetime
        start_date_dt = pd.to_datetime(start_date)
        end_date_dt = pd.to_datetime(end_date)
        
        df_filtrado = ejecutar_consulta_filtrada(start_date_dt, end_date_dt)
        df_filtrado['fecha_venta'] = pd.to_datetime(df_filtrado['fecha_venta'])
        
        # Aplicar filtro de fechas
        mask = (df_filtrado['fecha_venta'] >= start_date_dt) & (df_filtrado['fecha_venta'] <= end_date_dt)
        df_filtrado = df_filtrado.loc[mask]
        
        # Aplicar otros filtros
        if vendedor:
            df_filtrado = df_filtrado[df_filtrado['vendedor'].isin(vendedor)]
        if cliente:
            df_filtrado = df_filtrado[df_filtrado['cliente'].isin(cliente)]
        if marca:
            df_filtrado = df_filtrado[df_filtrado['marca'].isin(marca)]
        if departamento:
            df_filtrado = df_filtrado[df_filtrado['departamento'].isin(departamento)]
        if esquema_precios:
            df_filtrado = df_filtrado[df_filtrado['esquema'].isin(esquema_precios)]
        
        if busqueda_producto:
            df_filtrado = df_filtrado[
                df_filtrado['producto'].str.contains(busqueda_producto, case=False) |
                df_filtrado['codigo_barras'].astype(str).str.contains(busqueda_producto, case=False) |
                df_filtrado['clave_producto'].astype(str).str.contains(busqueda_producto, case=False)
            ]

        # Crear gráfico de pie
        fig_vendedor = px.pie(
            df_filtrado.groupby('vendedor')['importe_ventas'].sum().reset_index(),
            names='vendedor',
            values='importe_ventas',
            title='Participación de Ventas por Vendedor',
            color_discrete_sequence=px.colors.qualitative.Pastel
        )

        fig_marca = px.bar(
            df_filtrado.groupby('marca')['importe_ventas'].sum().reset_index(),
            x='marca', y='importe_ventas',
            title='Ventas por Marca',
            color='marca',
            color_discrete_sequence=px.colors.qualitative.Set3
        )

        delta_dias = (end_date_dt - start_date_dt).days
        
        if delta_dias <= 7:
            df_evolucion = df_filtrado.groupby(df_filtrado['fecha_venta'].dt.date)['importe_ventas'].sum().reset_index()
            df_evolucion['fecha_venta'] = pd.to_datetime(df_evolucion['fecha_venta'])
            title = f'Evolución Diaria de Ventas ({start_date_dt.strftime("%d/%m/%Y")} al {end_date_dt.strftime("%d/%m/%Y")})'
        elif delta_dias <= 31:
            df_evolucion = df_filtrado.groupby(df_filtrado['fecha_venta'].dt.to_period('W'))['importe_ventas'].sum().reset_index()
            df_evolucion['fecha_venta'] = df_evolucion['fecha_venta'].dt.to_timestamp()
            title = f'Evolución Semanal de Ventas ({start_date_dt.strftime("%d/%m/%Y")} al {end_date_dt.strftime("%d/%m/%Y")})'
        else:
            df_evolucion = df_filtrado.groupby(df_filtrado['fecha_venta'].dt.to_period('M'))['importe_ventas'].sum().reset_index()
            df_evolucion['fecha_venta'] = df_evolucion['fecha_venta'].dt.to_timestamp()
            title = f'Evolución Mensual de Ventas ({start_date_dt.strftime("%d/%m/%Y")} al {end_date_dt.strftime("%d/%m/%Y")})'

        fig_evolucion = px.line(
            df_evolucion,
            x='fecha_venta', 
            y='importe_ventas',
            title=title,
            labels={'fecha_venta': 'Fecha', 'importe_ventas': 'Ventas'},
            line_shape='linear'
        )
        
        fig_evolucion.update_xaxes(
            tickformat="%d/%m/%Y",
            tickangle=45
        )

        total_ventas = df_filtrado['importe_ventas'].sum()
        total_costos = df_filtrado['Costo_Venta'].sum()
        margen_ganancia = total_ventas - total_costos

        # Seleccionar solo las columnas deseadas para la tabla
        columnas_deseadas = ['codigo_barras', 'producto', 'Costo_Venta', 'cantidad_vendida', 'importe_ventas']
        df_tabla = df_filtrado[columnas_deseadas]

        return (
            df_tabla.to_dict('records'),
            fig_vendedor,
            fig_marca,
            fig_evolucion,
            f"Total Ventas: ${total_ventas:,.2f}",
            f"Total Costos: ${total_costos:,.2f}",
            f"Margen Ganancia: ${margen_ganancia:,.2f}"
        )

    # Callback para exportar datos
    @dash_app.callback(
        Output('btn-exportar', 'n_clicks'),
        Input('btn-exportar', 'n_clicks'),
        State('tabla-ventas', 'data'),
        prevent_initial_call=True
    )
    def exportar_csv(n_clicks, datos_tabla):
        if n_clicks and datos_tabla:
            df = pd.DataFrame(datos_tabla)
            df.to_csv('ventas_filtradas.csv', index=False)
        return n_clicks

    dash_bp = Blueprint('dash_bp', __name__)
    return dash_bp