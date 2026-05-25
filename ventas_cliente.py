from dash import Dash, dcc, html, dash_table, Input, Output, State
import pandas as pd
from sqlalchemy import create_engine
import dash_bootstrap_components as dbc
from flask_caching import Cache
from datetime import datetime
import dash

def init_dash_ventas_cliente_app(flask_app):
    # --- Conexión a la base de datos ---
    DATABASE_URI = "mssql+pyodbc://sa:S%40na%2As1@26.88.149.22/DB_SANFALIFE_SS?driver=ODBC+Driver+17+for+SQL+Server"
    engine = create_engine(DATABASE_URI)

    # --- Inicialización de la app ---
    dash_app = Dash(__name__, server=flask_app, url_base_pathname='/ventas_cliente/', external_stylesheets=[dbc.themes.BOOTSTRAP])
    cache = Cache(dash_app.server, config={
        'CACHE_TYPE': 'filesystem',
        'CACHE_DIR': 'cache-directory',
        'CACHE_DEFAULT_TIMEOUT': 86400
    })

    # --- Utilidad para filtro de fechas ---
    def build_date_clause(use_dates, start_date, end_date, alias=None):
        """Construye una cláusula de fechas segura, con alias opcional."""
        if not use_dates or not start_date or not end_date:
            return ""
        col = f"{alias}.Vn_Fecha" if alias else "Vn_Fecha"
        return f" AND CAST({col} AS DATE) BETWEEN '{start_date}' AND '{end_date}' "

    # --- Consultas con caché ---
    @cache.memoize()
    def obtener_clientes():
        query = """
        SELECT DISTINCT c.Cl_Cve_Cliente, c.Cl_Descripcion, c.cl_esquema_precio
        FROM cliente c
        JOIN venta v ON v.Cl_Cve_Cliente = c.Cl_Cve_Cliente
        WHERE c.Cl_Cve_Cliente IS NOT NULL
        ORDER BY c.Cl_Descripcion
        """
        return pd.read_sql(query, engine)

    @cache.memoize()
    def obtener_ventas_cliente(cliente_id, use_dates=False, start_date=None, end_date=None):
        date_clause = build_date_clause(use_dates, start_date, end_date, alias='v')
        query = f"""
        SELECT p.Pr_Cve_Producto AS clave_producto, p.Pr_Descripcion AS producto,
               SUM(v.Vn_Cantidad_Control_1) AS cantidad_vendida,
               SUM(v.Vn_Precio_Neto_Importe) AS importe_total
        FROM venta v
        JOIN producto p ON p.Pr_Cve_Producto = v.Pr_Cve_Producto
        WHERE v.Cl_Cve_Cliente = '{cliente_id}' AND v.Es_Cve_Estado <> 'CA'
        {date_clause}
        GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion
        ORDER BY cantidad_vendida DESC
        """
        return pd.read_sql(query, engine)

    @cache.memoize()
    def obtener_productos_comprados_sin_existencia(cliente_id, use_dates=False, start_date=None, end_date=None):
        date_clause = build_date_clause(use_dates, start_date, end_date, alias='v')
        query = f"""
        SELECT p.Pr_Cve_Producto AS clave_producto, p.Pr_Descripcion AS producto,
               d.Dp_Descripcion AS departamento,
               SUM(v.Vn_Cantidad_Control_1) AS cantidad_vendida,
               SUM(v.Vn_Precio_Neto_Importe) AS importe_total
        FROM venta v
        JOIN producto p ON p.Pr_Cve_Producto = v.Pr_Cve_Producto
        LEFT JOIN departamento d ON d.Dp_Cve_Departamento = p.Dp_Cve_Departamento
        LEFT JOIN Existencia ex ON ex.Pr_Cve_Producto = p.Pr_Cve_Producto
             AND ex.Al_Cve_Almacen = '0001' AND ex.Sc_Cve_Sucursal = '0001'
        WHERE v.Cl_Cve_Cliente = '{cliente_id}' AND v.Es_Cve_Estado <> 'CA'
        {date_clause}
        AND (ex.Ex_Cantidad_Control_1 IS NULL OR ex.Ex_Cantidad_Control_1 <= 0)
        GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion, d.Dp_Descripcion
        ORDER BY cantidad_vendida DESC
        """
        return pd.read_sql(query, engine)

    @cache.memoize()
    def obtener_productos_comprados_con_existencia(cliente_id, esquema, use_dates=False, start_date=None, end_date=None):
        date_clause = build_date_clause(use_dates, start_date, end_date, alias='v')
        query = f"""
        SELECT p.Pr_Cve_Producto AS clave_producto, p.Pr_Descripcion AS producto,
               d.Dp_Descripcion AS departamento, ex.Ex_Cantidad_Control_1 AS existencia,
               SUM(v.Vn_Cantidad_Control_1) AS cantidad_vendida,
               CASE {esquema}
                   WHEN 1 THEN pp.Pp_Precio_1
                   WHEN 3 THEN pp.Pp_Precio_3
                   WHEN 4 THEN pp.Pp_Precio_4
                   WHEN 5 THEN pp.Pp_Precio_5
               END AS precio_actual
        FROM venta v
        JOIN producto p ON p.Pr_Cve_Producto = v.Pr_Cve_Producto
        JOIN Producto_Precio pp ON pp.Pr_Cve_Producto = p.Pr_Cve_Producto
        LEFT JOIN departamento d ON d.Dp_Cve_Departamento = p.Dp_Cve_Departamento
        LEFT JOIN Existencia ex ON ex.Pr_Cve_Producto = p.Pr_Cve_Producto
             AND ex.Al_Cve_Almacen = '0001' AND ex.Sc_Cve_Sucursal = '0001'
        WHERE v.Cl_Cve_Cliente = '{cliente_id}' AND v.Es_Cve_Estado <> 'CA'
        {date_clause}
        AND ex.Ex_Cantidad_Control_1 > 0
        GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion, d.Dp_Cve_Departamento, d.Dp_Descripcion,
                 ex.Ex_Cantidad_Control_1, pp.Pp_Precio_1, pp.Pp_Precio_3, pp.Pp_Precio_4, pp.Pp_Precio_5
        ORDER BY cantidad_vendida DESC
        """
        return pd.read_sql(query, engine)

    # --- Corregidas las subconsultas con alias ---
    @cache.memoize()
    def obtener_sugerencias(cliente_id, esquema, use_dates=False, start_date=None, end_date=None):
        date_clause_v = build_date_clause(use_dates, start_date, end_date, alias='v')
        date_clause_noalias = build_date_clause(use_dates, start_date, end_date, alias=None)
        query = f"""
        SELECT TOP 100
            pr.Pr_Cve_Producto AS clave_producto,
            pr.Pr_Barras AS codigo_barras,
            pr.Pr_Descripcion AS producto,
            d.Dp_Descripcion AS departamento,
            m.Mr_Descripcion AS marca,
            ex.Ex_Cantidad_Control_1 AS existencia,
            CASE {esquema}
                WHEN 1 THEN pp.Pp_Precio_1
                WHEN 3 THEN pp.Pp_Precio_3
                WHEN 4 THEN pp.Pp_Precio_4
                WHEN 5 THEN pp.Pp_Precio_5
            END AS precio_sugerido
        FROM producto pr
        JOIN Producto_Precio pp ON pp.Pr_Cve_Producto = pr.Pr_Cve_Producto
        LEFT JOIN departamento d ON d.Dp_Cve_Departamento = pr.Dp_Cve_Departamento
        LEFT JOIN marca m ON m.Mr_Cve_Marca = pr.Mr_Cve_Marca
        LEFT JOIN Existencia ex ON ex.Pr_Cve_Producto = pr.Pr_Cve_Producto
             AND ex.Al_Cve_Almacen = '0001' AND ex.Sc_Cve_Sucursal = '0001'
        WHERE pr.Dp_Cve_Departamento IN (
            SELECT DISTINCT pr2.Dp_Cve_Departamento
            FROM venta v
            JOIN producto pr2 ON pr2.Pr_Cve_Producto = v.Pr_Cve_Producto
            WHERE v.Cl_Cve_Cliente = '{cliente_id}' {date_clause_v}
        )
        AND pr.Pr_Cve_Producto NOT IN (
            SELECT DISTINCT Pr_Cve_Producto
            FROM venta
            WHERE Cl_Cve_Cliente = '{cliente_id}' {date_clause_noalias}
        )
        AND ex.Ex_Cantidad_Control_1 > 0
        ORDER BY ex.Ex_Cantidad_Control_1 DESC
        """
        return pd.read_sql(query, engine)

    @cache.memoize()
    def obtener_sugerencias_top_productos(cliente_id, esquema, use_dates=False, start_date=None, end_date=None):
        date_clause_v = build_date_clause(use_dates, start_date, end_date, alias='v')
        date_clause_noalias = build_date_clause(use_dates, start_date, end_date, alias=None)
        query = f"""
        WITH TopProductos AS (
            SELECT TOP 5 
                p.Pr_Cve_Producto, 
                p.Pr_Descripcion,
                p.Dp_Cve_Departamento,
                SUM(v.Vn_Cantidad_Control_1) AS cantidad_total
            FROM venta v
            JOIN producto p ON p.Pr_Cve_Producto = v.Pr_Cve_Producto
            WHERE v.Cl_Cve_Cliente = '{cliente_id}' AND v.Es_Cve_Estado <> 'CA'
            {date_clause_v}
            GROUP BY p.Pr_Cve_Producto, p.Pr_Descripcion, p.Dp_Cve_Departamento
            ORDER BY cantidad_total DESC
        )
        SELECT 
            tp.Pr_Descripcion AS producto_base,
            p.Pr_Cve_Producto AS clave_producto,
            p.Pr_Descripcion AS producto,
            d.Dp_Descripcion AS departamento,
            ex.Ex_Cantidad_Control_1 AS existencia,
            CASE {esquema}
                WHEN 1 THEN pp.Pp_Precio_1
                WHEN 3 THEN pp.Pp_Precio_3
                WHEN 4 THEN pp.Pp_Precio_4
                WHEN 5 THEN pp.Pp_Precio_5
            END AS precio_sugerido
        FROM TopProductos tp
        JOIN producto p ON p.Dp_Cve_Departamento = tp.Dp_Cve_Departamento
        JOIN Producto_Precio pp ON pp.Pr_Cve_Producto = p.Pr_Cve_Producto
        LEFT JOIN departamento d ON d.Dp_Cve_Departamento = p.Dp_Cve_Departamento
        LEFT JOIN Existencia ex ON ex.Pr_Cve_Producto = p.Pr_Cve_Producto
             AND ex.Al_Cve_Almacen = '0001' AND ex.Sc_Cve_Sucursal = '0001'
        WHERE p.Pr_Cve_Producto NOT IN (
            SELECT DISTINCT Pr_Cve_Producto FROM venta
            WHERE Cl_Cve_Cliente = '{cliente_id}' {date_clause_noalias}
        )
        AND ex.Ex_Cantidad_Control_1 > 0
        ORDER BY tp.cantidad_total DESC, ex.Ex_Cantidad_Control_1 DESC
        """
        return pd.read_sql(query, engine)
    #
    # --- Layout principal ---
    clientes_df = obtener_clientes()
    cliente_options = [{'label': f"{row.Cl_Descripcion} ({row.Cl_Cve_Cliente})", 'value': row.Cl_Cve_Cliente} for _, row in clientes_df.iterrows()]

    dash_app.layout = dbc.Container([
        html.Div([
            html.H2("Ventas y Sugerencias por Cliente", className="my-4 text-center text-primary"),
            
            # BOTÓN NUEVO PARA IR A ANÁLISIS POR PRODUCTO/MARCA
            dbc.Row([
                dbc.Col([
                    html.Div([
                        html.A(
                            dbc.Button("🔍 Ir a Análisis por Producto/Marca", 
                                    color="info", 
                                    size="sm", 
                                    className="me-2"),
                            href="/analisis_producto_marca/",
                            target="_blank"
                        ),
                        html.Small(" (Abre en nueva pestaña)", className="text-muted")
                    ], className="text-center mb-3")
                ], width=12)
            ]),
        ]),

        dbc.Row([
            dbc.Col([
                html.Label("Selecciona Cliente", className="fw-bold text-primary"),
                dcc.Dropdown(id='cliente-dropdown', options=cliente_options, placeholder="Selecciona cliente")
            ], width=6),
            dbc.Col([
                html.Label("Filtro de Fecha (deshabilitado por defecto)", className="fw-bold text-primary"),
                dbc.Row([
                    dbc.Col(dbc.Checklist(
                        options=[{"label": "Activar filtro de fechas", "value": 1}],
                        value=[],
                        id="date-switch",
                        switch=True
                    )),
                    dbc.Col(dcc.DatePickerRange(
                        id='date-picker-range',
                        start_date=None,
                        end_date=None,
                        disabled=True,
                        display_format='YYYY-MM-DD'
                    ))
                ])
            ], width=6)
        ], className="mb-4"),

        # ... el resto del layout permanece igual ...

        # --- Descargas ---
        dcc.Download(id="download-ventas"),
        dcc.Download(id="download-recompra"),
        dcc.Download(id="download-sin-existencia"),
        dcc.Download(id="download-sugerencias-top"),
        dcc.Download(id="download-sugerencias"),

        # --- Tablas con botones ---
        html.H5("Productos Vendidos", className="text-secondary mt-3"),
        dbc.Button("Descargar Excel", id="btn-ventas", color="success", className="mb-2"),
        dash_table.DataTable(id='tabla-ventas', page_size=10),

        html.H5("Productos para Recompra (con existencia)", className="text-secondary mt-4"),
        dbc.Button("Descargar Excel", id="btn-recompra", color="success", className="mb-2"),
        dash_table.DataTable(id='tabla-recompra', page_size=10),

        html.H5("Productos Comprados (Sin Existencia)", className="text-secondary mt-4"),
        dbc.Button("Descargar Excel", id="btn-sin-existencia", color="success", className="mb-2"),
        dash_table.DataTable(id='tabla-sin-existencia', page_size=10),

        html.H5("Sugerencias basadas en tus productos más comprados", className="text-secondary mt-4"),
        dbc.Button("Descargar Excel", id="btn-sugerencias-top", color="success", className="mb-2"),
        dash_table.DataTable(id='tabla-sugerencias-top', page_size=10),

        html.H5("Top 100 Productos Sugeridos (por departamento)", className="text-secondary mt-4"),
        dbc.Button("Descargar Excel", id="btn-sugerencias", color="success", className="mb-2"),
        dash_table.DataTable(id='tabla-sugerencias', page_size=10)
    ], fluid=True)

    # --- Callbacks ---
    @dash_app.callback(Output('date-picker-range', 'disabled'), Input('date-switch', 'value'))
    def toggle_datepicker(switch_value):
        return False if switch_value else True

    @dash_app.callback(
        [Output('tabla-ventas', 'data'),
         Output('tabla-recompra', 'data'),
         Output('tabla-sin-existencia', 'data'),
         Output('tabla-sugerencias-top', 'data'),
         Output('tabla-sugerencias', 'data')],
        Input('cliente-dropdown', 'value'),
        Input('date-switch', 'value'),
        Input('date-picker-range', 'start_date'),
        Input('date-picker-range', 'end_date')
    )
    def actualizar_tablas(cliente_id, date_switch_value, start_date, end_date):
        if not cliente_id:
            return [], [], [], [], []
        use_dates = bool(date_switch_value)
        esquema = int(clientes_df.loc[clientes_df['Cl_Cve_Cliente'] == cliente_id, 'cl_esquema_precio'].iloc[0])
        df_ventas = obtener_ventas_cliente(cliente_id, use_dates, start_date, end_date)
        df_recompra = obtener_productos_comprados_con_existencia(cliente_id, esquema, use_dates, start_date, end_date)
        df_sin = obtener_productos_comprados_sin_existencia(cliente_id, use_dates, start_date, end_date)
        df_top = obtener_sugerencias_top_productos(cliente_id, esquema, use_dates, start_date, end_date)
        df_sug = obtener_sugerencias(cliente_id, esquema, use_dates, start_date, end_date)
        return [df_ventas.to_dict('records'), df_recompra.to_dict('records'), df_sin.to_dict('records'),
                df_top.to_dict('records'), df_sug.to_dict('records')]

    # --- Descargas Excel ---
    def generar_excel(datos, nombre):
        if not datos:
            return dash.no_update
        df = pd.DataFrame(datos)
        hoy = datetime.now().strftime("%Y-%m-%d")
        return dcc.send_data_frame(df.to_excel, f"{nombre}_{hoy}.xlsx", index=False)

    @dash_app.callback(Output("download-ventas", "data"), Input("btn-ventas", "n_clicks"),
                       State('tabla-ventas', 'data'), prevent_initial_call=True)
    def dl_ventas(n, data): return generar_excel(data, "productos_vendidos")

    @dash_app.callback(Output("download-recompra", "data"), Input("btn-recompra", "n_clicks"),
                       State('tabla-recompra', 'data'), prevent_initial_call=True)
    def dl_recompra(n, data): return generar_excel(data, "productos_recompra")

    @dash_app.callback(Output("download-sin-existencia", "data"), Input("btn-sin-existencia", "n_clicks"),
                       State('tabla-sin-existencia', 'data'), prevent_initial_call=True)
    def dl_sin_existencia(n, data): return generar_excel(data, "productos_sin_existencia")

    @dash_app.callback(Output("download-sugerencias-top", "data"), Input("btn-sugerencias-top", "n_clicks"),
                       State('tabla-sugerencias-top', 'data'), prevent_initial_call=True)
    def dl_sugerencias_top(n, data): return generar_excel(data, "sugerencias_top")

    @dash_app.callback(Output("download-sugerencias", "data"), Input("btn-sugerencias", "n_clicks"),
                       State('tabla-sugerencias', 'data'), prevent_initial_call=True)
    def dl_sugerencias(n, data): return generar_excel(data, "sugerencias")

    return dash_app
