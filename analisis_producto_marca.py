from dash import Dash, dcc, html, dash_table, Input, Output, State
import pandas as pd
from sqlalchemy import create_engine
import dash_bootstrap_components as dbc
from flask_caching import Cache
from datetime import datetime
import dash

def init_dash_analisis_producto_marca_app(flask_app):
    # --- Conexión a la base de datos ---
    DATABASE_URI = "mssql+pyodbc://sa:S%40na%2As1@26.88.149.22/DB_SANFALIFE_SS?driver=ODBC+Driver+17+for+SQL+Server"
    engine = create_engine(DATABASE_URI)

    # --- Inicialización de la app ---
    dash_app = Dash(__name__, server=flask_app, url_base_pathname='/analisis_producto_marca/', external_stylesheets=[dbc.themes.BOOTSTRAP])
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
    def obtener_productos():
        query = """
        SELECT DISTINCT p.Pr_Cve_Producto, p.Pr_Descripcion, d.Dp_Descripcion as departamento,
               p.Mr_Cve_Marca, m.Mr_Descripcion as marca
        FROM producto p
        LEFT JOIN departamento d ON d.Dp_Cve_Departamento = p.Dp_Cve_Departamento
        LEFT JOIN marca m ON m.Mr_Cve_Marca = p.Mr_Cve_Marca
        WHERE p.Pr_Cve_Producto IS NOT NULL
        ORDER BY p.Pr_Descripcion
        """
        return pd.read_sql(query, engine)

    @cache.memoize()
    def obtener_marcas():
        query = """
        SELECT DISTINCT Mr_Cve_Marca, Mr_Descripcion
        FROM marca
        WHERE Mr_Cve_Marca IS NOT NULL
        ORDER BY Mr_Descripcion
        """
        return pd.read_sql(query, engine)

    @cache.memoize()
    def obtener_clientes_por_producto(producto_id, use_dates=False, start_date=None, end_date=None):
        if not producto_id:
            return pd.DataFrame()
        
        date_clause = build_date_clause(use_dates, start_date, end_date, alias='v')
        query = f"""
        SELECT 
            c.Cl_Cve_Cliente,
            c.Cl_Descripcion AS cliente,
            c.cl_esquema_precio,
            SUM(v.Vn_Cantidad_Control_1) AS cantidad_total,
            SUM(v.Vn_Precio_Neto_Importe) AS importe_total,
            COUNT(DISTINCT v.Vn_Folio) AS numero_ventas,
            MAX(v.Vn_Fecha) AS ultima_compra
        FROM venta v
        JOIN cliente c ON c.Cl_Cve_Cliente = v.Cl_Cve_Cliente
        WHERE v.Pr_Cve_Producto = '{producto_id}' AND v.Es_Cve_Estado <> 'CA'
        {date_clause}
        GROUP BY c.Cl_Cve_Cliente, c.Cl_Descripcion, c.cl_esquema_precio
        ORDER BY cantidad_total DESC
        """
        return pd.read_sql(query, engine)

    @cache.memoize()
    def obtener_clientes_por_marca(marca_id, use_dates=False, start_date=None, end_date=None):
        if not marca_id:
            return pd.DataFrame()
            
        date_clause = build_date_clause(use_dates, start_date, end_date, alias='v')
        query = f"""
        SELECT 
            c.Cl_Cve_Cliente,
            c.Cl_Descripcion AS cliente,
            c.cl_esquema_precio,
            p.Pr_Cve_Producto,
            p.Pr_Descripcion AS producto,
            SUM(v.Vn_Cantidad_Control_1) AS cantidad_total,
            SUM(v.Vn_Precio_Neto_Importe) AS importe_total,
            COUNT(DISTINCT v.Vn_Folio) AS numero_ventas,
            MAX(v.Vn_Fecha) AS ultima_compra
        FROM venta v
        JOIN cliente c ON c.Cl_Cve_Cliente = v.Cl_Cve_Cliente
        JOIN producto p ON p.Pr_Cve_Producto = v.Pr_Cve_Producto
        WHERE p.Mr_Cve_Marca = '{marca_id}' AND v.Es_Cve_Estado <> 'CA'
        {date_clause}
        GROUP BY c.Cl_Cve_Cliente, c.Cl_Descripcion, c.cl_esquema_precio, p.Pr_Cve_Producto, p.Pr_Descripcion
        ORDER BY cantidad_total DESC
        """
        return pd.read_sql(query, engine)

    @cache.memoize()
    def obtener_detalle_compras_cliente(cliente_id, use_dates=False, start_date=None, end_date=None):
        if not cliente_id:
            return pd.DataFrame()
            
        date_clause = build_date_clause(use_dates, start_date, end_date, alias='v')
        query = f"""
        SELECT 
            v.Vn_Fecha AS fecha_venta,
            v.Vn_Folio AS folio,
            p.Pr_Descripcion AS producto,
            v.Vn_Cantidad_Control_1 AS cantidad,
            v.Vn_Precio_Neto_Importe AS importe,
            v.Vn_Precio_neto AS precio_unitario
        FROM venta v
        JOIN producto p ON p.Pr_Cve_Producto = v.Pr_Cve_Producto
        WHERE v.Cl_Cve_Cliente = '{cliente_id}' 
          AND v.Es_Cve_Estado <> 'CA'
        {date_clause}
        ORDER BY v.Vn_Fecha DESC
        """
        return pd.read_sql(query, engine)

    # --- Layout principal ---
    productos_df = obtener_productos()
    marcas_df = obtener_marcas()
    
    producto_options = [{'label': f"{row.Pr_Descripcion} ({row.Pr_Cve_Producto}) - {row.marca}", 'value': row.Pr_Cve_Producto} for _, row in productos_df.iterrows()]
    marca_options = [{'label': row.Mr_Descripcion, 'value': row.Mr_Cve_Marca} for _, row in marcas_df.iterrows()]

    dash_app.layout = dbc.Container([
        html.Div([
            html.H2("🔍 Análisis por Producto y Marca", className="my-4 text-center text-primary"),
            html.P("Selecciona un producto o marca para ver qué clientes los han comprado", 
                  className="text-center text-muted mb-4"),
            
            dbc.Button("← Volver a Ventas por Cliente", 
                      color="outline-primary", 
                      href="/ventas_cliente/",
                      className="mb-4")
        ]),

        dbc.Row([
            dbc.Col([
                html.Label("Buscar por Producto", className="fw-bold text-primary"),
                dcc.Dropdown(
                    id='producto-dropdown', 
                    options=producto_options, 
                    placeholder="Selecciona un producto...",
                    clearable=True
                )
            ], width=6),
            dbc.Col([
                html.Label("Buscar por Marca", className="fw-bold text-primary"),
                dcc.Dropdown(
                    id='marca-dropdown', 
                    options=marca_options, 
                    placeholder="Selecciona una marca...",
                    clearable=True
                )
            ], width=6),
        ], className="mb-4"),

        dbc.Row([
            dbc.Col([
                html.Label("Filtro de Fechas", className="fw-bold text-primary"),
                dbc.Row([
                    dbc.Col(dbc.Checklist(
                        options=[{"label": "Activar filtro de fechas", "value": 1}],
                        value=[],
                        id="date-switch",
                        switch=True
                    ), width="auto"),
                    dbc.Col(dcc.DatePickerRange(
                        id='date-picker-range',
                        start_date=datetime.now().replace(day=1),
                        end_date=datetime.now(),
                        disabled=True,
                        display_format='YYYY-MM-DD'
                    ), width="auto")
                ], align="center")
            ], width=12)
        ], className="mb-4"),

        # --- Información de selección ---
        html.Div(id='info-seleccion', className="mt-4 p-3 bg-light rounded"),

        # --- Descargas ---
        dcc.Download(id="download-clientes"),
        dcc.Download(id="download-detalle"),

        # --- Tablas principales ---
        html.H5("📊 Clientes que han comprado", className="text-secondary mt-4"),
        dbc.Button("📥 Descargar Excel", id="btn-clientes", color="success", className="mb-2"),
        dash_table.DataTable(
            id='tabla-clientes', 
            page_size=10,
            style_cell={'textAlign': 'left'},
            style_header={'backgroundColor': 'lightgrey', 'fontWeight': 'bold'},
            row_selectable='single'
        ),

        html.H5("📋 Detalle de Compras del Cliente Seleccionado", className="text-secondary mt-4"),
        dbc.Button("📥 Descargar Excel", id="btn-detalle", color="success", className="mb-2"),
        dash_table.DataTable(
            id='tabla-detalle-compras', 
            page_size=10,
            style_cell={'textAlign': 'left'},
            style_header={'backgroundColor': 'lightgrey', 'fontWeight': 'bold'}
        ),

    ], fluid=True)

    # --- Callbacks ---
    @dash_app.callback(
        Output('date-picker-range', 'disabled'),
        Input('date-switch', 'value')
    )
    def toggle_datepicker(switch_value):
        return not bool(switch_value)

    # Actualizar información de selección y tabla de clientes
    @dash_app.callback(
        [Output('tabla-clientes', 'data'),
         Output('info-seleccion', 'children')],
        [Input('producto-dropdown', 'value'),
         Input('marca-dropdown', 'value'),
         Input('date-switch', 'value'),
         Input('date-picker-range', 'start_date'),
         Input('date-picker-range', 'end_date')]
    )
    def actualizar_tablas(producto_id, marca_id, date_switch_value, start_date, end_date):
        use_dates = bool(date_switch_value)
        
        df_clientes = pd.DataFrame()
        info_text = "Selecciona un producto o una marca para ver los clientes que han comprado"
        
        if producto_id:
            df_clientes = obtener_clientes_por_producto(producto_id, use_dates, start_date, end_date)
            producto_info = productos_df[productos_df['Pr_Cve_Producto'] == producto_id].iloc[0]
            info_text = f"🔹 Producto: {producto_info['Pr_Descripcion']} | Marca: {producto_info['marca']} | Departamento: {producto_info['departamento']} | Clientes: {len(df_clientes)}"
        
        elif marca_id:
            df_clientes = obtener_clientes_por_marca(marca_id, use_dates, start_date, end_date)
            marca_info = marcas_df[marcas_df['Mr_Cve_Marca'] == marca_id].iloc[0]
            info_text = f"🏷️ Marca: {marca_info['Mr_Descripcion']} | Clientes únicos: {len(df_clientes)} | Productos vendidos: {df_clientes['Pr_Cve_Producto'].nunique() if not df_clientes.empty else 0}"
        
        return [df_clientes.to_dict('records'), 
                html.P(info_text, className="mb-0 fw-bold text-primary")]

    # Actualizar tabla de detalle cuando se selecciona un cliente
    @dash_app.callback(
        Output('tabla-detalle-compras', 'data'),
        [Input('tabla-clientes', 'selected_rows'),
         Input('tabla-clientes', 'data'),
         Input('date-switch', 'value'),
         Input('date-picker-range', 'start_date'),
         Input('date-picker-range', 'end_date')]
    )
    def actualizar_detalle_compras(selected_rows, data, date_switch_value, start_date, end_date):
        if not selected_rows or not data:
            return []
        
        use_dates = bool(date_switch_value)
        cliente_id = data[selected_rows[0]]['Cl_Cve_Cliente']
        df_detalle = obtener_detalle_compras_cliente(cliente_id, use_dates, start_date, end_date)
        
        return df_detalle.to_dict('records')

    # --- Descargas Excel ---
    def generar_excel(datos, nombre):
        if not datos:
            return dash.no_update
        df = pd.DataFrame(datos)
        hoy = datetime.now().strftime("%Y-%m-%d")
        return dcc.send_data_frame(df.to_excel, f"{nombre}_{hoy}.xlsx", index=False)

    @dash_app.callback(
        Output("download-clientes", "data"), 
        Input("btn-clientes", "n_clicks"),
        State('tabla-clientes', 'data'), 
        prevent_initial_call=True
    )
    def dl_clientes(n, data): 
        return generar_excel(data, "clientes_analisis")

    @dash_app.callback(
        Output("download-detalle", "data"), 
        Input("btn-detalle", "n_clicks"),
        State('tabla-detalle-compras', 'data'), 
        prevent_initial_call=True
    )
    def dl_detalle(n, data): 
        return generar_excel(data, "detalle_compras")

    return dash_app