import dash
from dash import dcc, html, Input, Output, State, dash_table, callback
import pandas as pd
import plotly.express as px
import dash_bootstrap_components as dbc
from sqlalchemy import create_engine
from datetime import datetime
import warnings

# Ignorar advertencias de pandas
warnings.filterwarnings('ignore')

# Configuración de la base de datos
DATABASE_URI = "mssql+pyodbc://sa:S%40na%2As1@CRONOS/DB_SANFALIFE_SS?driver=ODBC+Driver+17+for+SQL+Server"
engine = create_engine(DATABASE_URI)

# Inicializar la app
app = dash.Dash(__name__, external_stylesheets=[dbc.themes.BOOTSTRAP], suppress_callback_exceptions=True)

# Consulta SQL optimizada
QUERY_BASE = """
SELECT
    p.Pr_Descripcion AS Producto,
    p.Pr_Barras AS [Código Barras],
    c.Cl_Descripcion AS Cliente,
    d.Vn_Descripcion AS Vendedor,
    SUM(v.Vn_Cantidad_Control_1) AS [Ventas (uds)],
    SUM(v.Vn_Precio_Neto_Importe) AS [Ventas ($)],
    ISNULL((
        SELECT SUM(dc.Dc_Cantidad_Control_1)
        FROM devolucion_cliente dc
        WHERE dc.Pr_Cve_Producto = v.Pr_Cve_Producto 
        AND dc.Es_Cve_Estado <> 'CA'
        AND dc.dc_fecha >= DATEADD(MONTH, -6, GETDATE())
    ), 0) AS Devoluciones,
    ISNULL(SUM(e.piezas), 0) AS Stock,
    CASE
        WHEN MIN(e.caducidad) IS NOT NULL THEN CONVERT(varchar, MIN(e.caducidad), 23)
        ELSE NULL
    END AS [Caducidad Mín],
    CASE
        WHEN MAX(e.caducidad) IS NOT NULL THEN CONVERT(varchar, MAX(e.caducidad), 23)
        ELSE NULL
    END AS [Caducidad Máx]
FROM venta v
INNER JOIN producto p ON p.Pr_Cve_Producto = v.Pr_Cve_Producto
LEFT JOIN escaneos e ON e.pr_cve_producto = v.Pr_Cve_Producto
LEFT JOIN cliente c ON c.Cl_Cve_Cliente = v.Cl_Cve_Cliente
LEFT JOIN vendedor d ON d.Vn_Cve_Vendedor = v.Vn_Cve_Vendedor
WHERE v.Es_Cve_Estado <> 'CA'
AND v.vn_fecha >= DATEADD(MONTH, -6, GETDATE())
GROUP BY 
    p.Pr_Descripcion,
    p.Pr_Barras,
    c.Cl_Descripcion,
    d.Vn_Descripcion,
    v.Pr_Cve_Producto
ORDER BY [Ventas ($)] DESC
"""

def obtener_datos():
    try:
        df = pd.read_sql(QUERY_BASE, engine)
        df['Ventas ($)'] = df['Ventas ($)'].round(2)
        for col in ['Caducidad Mín', 'Caducidad Máx']:
            if col in df.columns:
                df[col] = pd.to_datetime(df[col], errors='coerce')
                df[col] = df[col].dt.strftime('%Y-%m-%d')
        return df
    except Exception as e:
        print(f"Error al obtener datos: {str(e)}")
        return pd.DataFrame(columns=[
            'Producto', 'Código Barras', 'Cliente', 'Vendedor',
            'Ventas (uds)', 'Ventas ($)', 'Devoluciones', 'Stock',
            'Caducidad Mín', 'Caducidad Máx'])

app.layout = dbc.Container([
    html.Div([
        html.H2("Reporte de Ventas vs Escaneos", className="text-center my-4"),
        html.P("Visualización de ventas, inventario y devoluciones", className="text-center text-muted mb-4")
    ]),

    dbc.Row([
        dbc.Col(dbc.Card([
            dbc.CardBody([
                html.H4("Total Ventas ($)", className="card-title text-primary"),
                html.H2(id="total-ventas", className="card-text")
            ])
        ], className="mb-4 shadow-sm"), md=4)
    ], justify="center"),

    dbc.Card([
        dbc.CardBody([
            dbc.Row([
                dbc.Col([
                    dbc.Label("Producto"),
                    dcc.Input(id='filtro-producto', placeholder="Nombre o código", type='text', debounce=True, className='form-control')
                ], md=4),

                dbc.Col([
                    dbc.Label("Cliente"),
                    dcc.Input(id='filtro-cliente', placeholder="Nombre del cliente", type='text', debounce=True, className='form-control')
                ], md=4),

                dbc.Col([
                    dbc.Label("Vendedor"),
                    dcc.Input(id='filtro-vendedor', placeholder="Nombre del vendedor", type='text', debounce=True, className='form-control')
                ], md=4),
            ], className='mb-3'),

            dbc.Row([
                dbc.Col([
                    dbc.ButtonGroup([
                        dbc.Button("Aplicar Filtros", id='btn-filtrar', color="primary", className="me-2"),
                        dbc.Button("Limpiar Filtros", id='btn-limpiar', color="secondary", className="me-2"),
                        dbc.Button("Descargar Excel", id='btn-descargar', color="success"),
                    ])
                ], className="text-center")
            ])
        ])
    ], className="mb-4"),

    dcc.Loading(
        children=[
            dash_table.DataTable(
                id='tabla-reporte',
                columns=[
                    {"name": col, "id": col} for col in ['Producto', 'Código Barras', 'Cliente', 'Vendedor', 'Ventas (uds)', 'Ventas ($)', 'Devoluciones', 'Stock', 'Caducidad Mín', 'Caducidad Máx']
                ],
                page_size=20,
                style_table={'overflowX': 'auto'},
                style_cell={'textAlign': 'left', 'padding': '10px'},
                style_header={'backgroundColor': '#f8f9fa', 'fontWeight': 'bold'}
            ),
            dbc.Row([
                dbc.Col(dbc.Card([
                    dbc.CardHeader("Top 10 Productos Vendidos"),
                    dbc.CardBody(dcc.Graph(id='grafico-top-productos'))
                ]), md=6),
                dbc.Col(dbc.Card([
                    dbc.CardHeader("Top 10 Productos con Devoluciones"),
                    dbc.CardBody(dcc.Graph(id='grafico-top-devoluciones'))
                ]), md=6)
            ])
        ]
    ),

    dcc.Download(id="download-excel"),
    dcc.Store(id='store-datos-filtrados')
], fluid=True)

@callback(
    Output('store-datos-filtrados', 'data'),
    Input('btn-filtrar', 'n_clicks'),
    State('filtro-producto', 'value'),
    State('filtro-cliente', 'value'),
    State('filtro-vendedor', 'value')
)
def filtrar_datos(n, producto, cliente, vendedor):
    df = obtener_datos()
    if df.empty:
        return {}
    if producto:
        df = df[df['Producto'].str.lower().str.contains(producto.lower()) | df['Código Barras'].astype(str).str.contains(producto)]
    if cliente:
        df = df[df['Cliente'].str.lower().str.contains(cliente.lower())]
    if vendedor:
        df = df[df['Vendedor'].str.lower().str.contains(vendedor.lower())]
    return df.to_dict('records')

@callback(
    [Output('tabla-reporte', 'data'),
     Output('grafico-top-productos', 'figure'),
     Output('grafico-top-devoluciones', 'figure'),
     Output('total-ventas', 'children')],
    Input('store-datos-filtrados', 'data')
)
def actualizar_tabla(data):
    if not data:
        raise PreventUpdate

    df = pd.DataFrame(data)

    fig_ventas = px.bar(
        df.groupby('Producto')['Ventas (uds)'].sum().nlargest(10).reset_index(),
        x='Producto', y='Ventas (uds)', color='Ventas (uds)',
        color_continuous_scale='Blues', title='Top Ventas')

    fig_devs = px.bar(
        df.groupby('Producto')['Devoluciones'].sum().nlargest(10).reset_index(),
        x='Producto', y='Devoluciones', color='Devoluciones',
        color_continuous_scale='Reds', title='Top Devoluciones')

    total_ventas = f"${df['Ventas ($)'].sum():,.2f}"

    return df.to_dict('records'), fig_ventas, fig_devs, total_ventas

@callback(
    Output("download-excel", "data"),
    Input("btn-descargar", "n_clicks"),
    State("store-datos-filtrados", "data"),
    prevent_initial_call=True
)
def descargar_excel(n, data):
    df = pd.DataFrame(data)
    filename = f"reporte_ventas_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return dcc.send_data_frame(df.to_excel, filename, index=False, sheet_name="Ventas")

@callback(
    [Output('filtro-producto', 'value'),
     Output('filtro-cliente', 'value'),
     Output('filtro-vendedor', 'value')],
    Input('btn-limpiar', 'n_clicks')
)
def limpiar_filtros(n):
    return None, None, None

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=8050)
