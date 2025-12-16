import streamlit as st
import pandas as pd
from supabase import create_client
import datetime
import altair as alt

# -----------------------------------------------------------------------------
# 1. CONFIGURACIÓN E INICIALIZACIÓN
# -----------------------------------------------------------------------------
st.set_page_config(page_title="Dashboard Gimnasio", layout="wide")

@st.cache_resource
def init_connection():
    url = st.secrets["supabase"]["url"]
    key = st.secrets["supabase"]["key"]
    return create_client(url, key)

supabase = init_connection()

# -----------------------------------------------------------------------------
# 2. CARGA DE DATOS (Estrategia de Joins vía API)
# -----------------------------------------------------------------------------
@st.cache_data(ttl=300)
def load_data():
    """
    Trae los datos cruzando tablas clave.
    Supabase permite 'nested selects' para simular JOINs.
    """
    # 1. Traer Sesiones + Datos de Cliente + Datos de Registro (Resultado)
    # Nota: registro_sesion es una relación 1:1 o 0:1 con sesion.
    query_sesiones = supabase.table('sesion').select(
        'id, fecha, nota, cliente(id, nombre), registro_sesion(completa, duracion_min, observaciones)'
    ).execute()
    
    # 2. Traer Estructura de Ejercicios (para el Top 15)
    # Necesitamos saber qué ejercicios se usaron. La ruta es larga:
    # Sesion -> Sesion_Etapa -> Etapa -> Etapa_Ejercicio -> Ejercicio
    # Para no sobrecargar, traeremos tablas auxiliares y cruzaremos en Pandas.
    
    # Traemos qué etapas se usaron en qué sesiones
    q_sesion_etapa = supabase.table('sesion_etapa').select('sesion_id, etapa_id').execute()
    
    # Traemos qué ejercicios hay en cada etapa
    q_etapa_ejer = supabase.table('etapa_ejercicio').select('etapa_id, ejercicio(nombre)').execute()

    return query_sesiones.data, q_sesion_etapa.data, q_etapa_ejer.data

try:
    data_sesiones, data_ses_etapa, data_etapa_ejer = load_data()
except Exception as e:
    st.error(f"Error conectando a Supabase: {e}")
    st.stop()

# -----------------------------------------------------------------------------
# 3. PROCESAMIENTO DE DATOS (Pandas)
# -----------------------------------------------------------------------------
# Convertir a DataFrame la data principal
df = pd.DataFrame(data_sesiones)

if not df.empty:
    # Aplanar JSON: Sacar datos de 'cliente' y 'registro_sesion' a columnas propias
    df['cliente_nombre'] = df['cliente'].apply(lambda x: x['nombre'] if x else 'Desconocido')
    
    # registro_sesion puede ser null si la sesión no se ha realizado aún
    df['completa'] = df['registro_sesion'].apply(lambda x: x['completa'] if x else False)
    df['duracion'] = df['registro_sesion'].apply(lambda x: x['duracion_min'] if x else 0)
    
    # Convertir fechas
    df['fecha'] = pd.to_datetime(df['fecha'])
else:
    # Crear estructura vacía para evitar errores si no hay datos
    df = pd.DataFrame(columns=['id', 'fecha', 'cliente_nombre', 'completa', 'duracion'])

# -----------------------------------------------------------------------------
# 4. SIDEBAR - FILTROS
# -----------------------------------------------------------------------------
st.sidebar.header("Filtros de Dashboard")

# [cite_start]Filtro Fechas [cite: 13]
min_date = df['fecha'].min().date() if not df.empty else datetime.date.today()
max_date = datetime.date.today()
startDate = st.sidebar.date_input("Fecha Inicio", min_date)
endDate = st.sidebar.date_input("Fecha Fin", max_date)

# [cite_start]Filtro Cliente (Por Nombre, ya que no hay RUT en schema) [cite: 14]
clientes_list = ["Todos"] + sorted(df['cliente_nombre'].unique().tolist())
selected_cliente = st.sidebar.selectbox("Seleccionar Cliente", clientes_list)

# [cite_start]Filtro Estado [cite: 15]
estado_opciones = ["Todos", "Completas", "Incompletas/Pendientes"]
selected_estado = st.sidebar.radio("Estado de Sesión", estado_opciones)

# --- APLICAR FILTROS ---
mask = (df['fecha'].dt.date >= startDate) & (df['fecha'].dt.date <= endDate)
df_filtered = df.loc[mask]

if selected_cliente != "Todos":
    df_filtered = df_filtered[df_filtered['cliente_nombre'] == selected_cliente]

if selected_estado == "Completas":
    df_filtered = df_filtered[df_filtered['completa'] == True]
elif selected_estado == "Incompletas/Pendientes":
    df_filtered = df_filtered[df_filtered['completa'] == False]

# -----------------------------------------------------------------------------
# [cite_start]5. KPIS (Métricas Clave) [cite: 19]
# -----------------------------------------------------------------------------
st.title("🏋️ Dashboard de Gestión - Gimnasio")

col1, col2, col3, col4 = st.columns(4)

with col1:
    st.metric("Total Sesiones", len(df_filtered))

with col2:
    # Clientes únicos en el periodo filtrado
    unique_clients = df_filtered['cliente_nombre'].nunique()
    st.metric("Clientes Activos", unique_clients)

with col3:
    # Adherencia: % de sesiones marcadas como completas vs total agendado
    total = len(df_filtered)
    completas = len(df_filtered[df_filtered['completa'] == True])
    adherencia = (completas / total * 100) if total > 0 else 0
    st.metric("Adherencia Global", f"{adherencia:.1f}%")

with col4:
    # Duración promedio (solo de las que tienen registro de duración)
    avg_dur = df_filtered[df_filtered['duracion'] > 0]['duracion'].mean()
    val_dur = f"{avg_dur:.0f} min" if not pd.isna(avg_dur) else "0 min"
    st.metric("Duración Promedio", val_dur)

st.divider()

# -----------------------------------------------------------------------------
# 6. GRÁFICOS
# -----------------------------------------------------------------------------

# [cite_start]--- A. Sesiones por Semana [cite: 20] ---
c1, c2 = st.columns([2, 1])

with c1:
    st.subheader("Evolución de Sesiones")
    if not df_filtered.empty:
        # Agrupamos por semana ('W') contando IDs
        chart_data = df_filtered.set_index('fecha').resample('W')['id'].count().reset_index()
        chart_data.columns = ['Semana', 'Cantidad Sesiones']
        
        grafico_linea = alt.Chart(chart_data).mark_line(point=True).encode(
            x='Semana',
            y='Cantidad Sesiones',
            tooltip=['Semana', 'Cantidad Sesiones']
        ).interactive()
        st.altair_chart(grafico_linea, use_container_width=True)
    else:
        st.info("No hay datos para mostrar el gráfico de evolución.")

# [cite_start]--- B. Top Ejercicios (Cálculo complejo) [cite: 21] ---
with c2:
    st.subheader("Top Ejercicios")
    
    # Lógica: Cruzar Sesiones Filtradas -> Sesion_Etapa -> Etapa_Ejercicio -> Ejercicio
    if not df_filtered.empty and data_ses_etapa and data_etapa_ejer:
        # 1. IDs de sesiones actuales
        ids_sesiones_filtradas = df_filtered['id'].tolist()
        
        # 2. Filtrar relación sesion-etapa
        df_se = pd.DataFrame(data_ses_etapa)
        df_se = df_se[df_se['sesion_id'].isin(ids_sesiones_filtradas)]
        
        # 3. Relación etapa-ejercicio (con nombre aplanado)
        df_ee = pd.DataFrame(data_etapa_ejer)
        if not df_ee.empty:
            df_ee['ejercicio_nombre'] = df_ee['ejercicio'].apply(lambda x: x['nombre'] if x else 'Unknown')
            
            # 4. Merge para contar
            # Unimos las etapas usadas en sesiones con los ejercicios de esas etapas
            merged = pd.merge(df_se, df_ee, on='etapa_id', how='inner')
            
            # 5. Contar
            top_ejercicios = merged['ejercicio_nombre'].value_counts().head(10).reset_index()
            top_ejercicios.columns = ['Ejercicio', 'Frecuencia']
            
            st.dataframe(top_ejercicios, hide_index=True, use_container_width=True)
        else:
            st.warning("No hay ejercicios vinculados a etapas.")
    else:
        st.info("Faltan datos para calcular el top ejercicios.")

# -----------------------------------------------------------------------------
# [cite_start]7. TABLA DE DETALLE Y DESCARGA [cite: 22, 23]
# -----------------------------------------------------------------------------
st.subheader("Detalle de Sesiones")
view_cols = ['fecha', 'cliente_nombre', 'completa', 'duracion', 'nota']
st.dataframe(df_filtered[view_cols], use_container_width=True)

csv = df_filtered[view_cols].to_csv(index=False).encode('utf-8')
st.download_button(
    "Descargar Reporte CSV",
    csv,
    "reporte_gym.csv",
    "text/csv",
    key='download-csv'
)