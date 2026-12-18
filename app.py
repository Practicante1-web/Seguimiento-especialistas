"""
Seguimiento de Visitas de Especialistas – Expansión OXXO
---------------------------------------------------------
Lee las respuestas de la encuesta Survey123 "Visitas en campo especialistas"
(directo desde ArcGIS o desde un archivo CSV / Excel) y muestra:
  - cuántos puntos lleva cada especialista y cuántos le faltan para la meta
  - si va al día, atrasado o ya cumplió
  - cuántos puntos son Base, Hogar, Receso y Nuevo Formato (y su %)
  - resumen por subgerente, gráficos y un Excel listo para Power BI

Para correrla:   streamlit run app.py
"""

import calendar
import io
import unicodedata
from datetime import date, datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st

# ---------------------------------------------------------------------------
# 1. CONFIGURACIÓN (aquí se cambian nombres, subgerentes y meta)
# ---------------------------------------------------------------------------
META_DEFECTO = 32

# Capa de resultados de la encuesta "Visitas en campo especialistas - Copiar"
URL_CAPA_DEFECTO = ("https://services.arcgis.com/mcvxP1ZaVXPjA6pf/arcgis/rest/services/"
                    "survey123_c4de585a07344a7783f51cd1f2c9c032/FeatureServer/0")

ESPECIALISTAS = [
    ("Diaz Ortiz Lina", "Isabel Monroy"),
    ("Acuna Rojas Jenny", "Angelica Diaz"),
    ("Lopez Candamil Martha Liliana", "Angelica Diaz"),
    ("Bolaños Diaz Carlos", "Angelica Diaz"),
    ("Rojas Romero Alejandra", "Tatiana Niño"),
    ("Laura Sofía Vecino Marrugo", "Isabel Monroy"),
    ("Valentina Valencia Marin", "Tatiana Niño"),
    ("Daniel Felipe Alvarez Calle", "Tatiana Niño"),
    ("Sebastian Elias Aponte", "Angelica Diaz"),
    ("Yurani Stefania Babativa Moreno", "Angelica Diaz"),
    ("Cristian Mauricio Forero Correa", "Angelica Diaz"),
    ("Diana Marcela Bautista Zamudio", "Angelica Diaz"),
    ("Andres Felipe Pulido", "Angelica Diaz"),
    ("Lina Maria Parra Merchan", "Isabel Monroy"),
    ("Mateo Rios Molano", "Angelica Diaz"),
    ("Nicolas Lugo Caceres", "Tatiana Niño"),
]

SEGMENTOS = ["Base", "Hogar", "Receso", "Nuevo Formato"]

# Palabras para encontrar cada columna sin importar si el archivo trae
# el nombre de la pregunta ("Especialista") o el nombre del campo ("especialista").
COLUMNAS_BUSCADAS = {
    "especialista": ["especialista"],
    "fecha": ["fecha de visita", "fecha_de_visita", "fecha visita", "fecha"],
    "segmento": ["segmento"],
    "estado": ["estado"],
    "tipo_inmueble": ["tipo de inmueble", "tipo_de_inmueble", "tipo inmueble"],
    "upz": ["upz"],
    "barrio": ["barrio"],
    "estrato": ["estrato"],
    "area_total": ["total area", "total_area"],
    "canon_propuesto": ["canon propuesto", "canon_propuesto"],
    "canon_oxxo": ["canon oxxo", "canon_oxxo"],
    "fecha_envio": ["creationdate", "fecha de creacion", "creation date"],
}

NOMBRES_BONITOS = {
    "especialista": "Especialista",
    "fecha": "Fecha de visita",
    "segmento": "Segmento",
    "estado": "Estado",
    "tipo_inmueble": "Tipo de inmueble",
    "upz": "UPZ",
    "barrio": "Barrio",
    "estrato": "Estrato",
    "area_total": "Total Área",
    "canon_propuesto": "Cánon Propuesto",
    "canon_oxxo": "Cánon Oxxo",
    "fecha_envio": "Fecha de envío (automática)",
}

COLOR_OXXO = "#C8102E"
COLORES_SEGMENTO = {
    "Base": "#C8102E",
    "Hogar": "#F2A900",
    "Receso": "#2E6DB4",
    "Nuevo Formato": "#3A9D5D",
    "Otro / sin segmento": "#9E9E9E",
}


# ---------------------------------------------------------------------------
# 2. FUNCIONES DE APOYO
# ---------------------------------------------------------------------------
def normalizar(texto) -> str:
    """Quita tildes, mayúsculas y espacios de más, para comparar textos."""
    if texto is None or (isinstance(texto, float) and pd.isna(texto)):
        return ""
    texto = unicodedata.normalize("NFKD", str(texto))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.lower().replace("_", " ").split())


def buscar_columna(columnas, palabras):
    """Devuelve la primera columna cuyo nombre coincide con alguna palabra."""
    norm = {c: normalizar(c) for c in columnas}
    for p in palabras:  # primero coincidencia exacta
        for c, n in norm.items():
            if n == normalizar(p):
                return c
    for p in palabras:  # luego coincidencia parcial
        for c, n in norm.items():
            if normalizar(p) in n:
                return c
    return None


@st.cache_data(ttl=3000, show_spinner="Iniciando sesión en ArcGIS…")
def pedir_token(usuario: str, clave: str) -> str:
    """Inicia sesión en ArcGIS Online y devuelve un token (dura ~1 hora). No gasta créditos."""
    usuario, clave = usuario.strip(), clave.strip()
    url = "https://www.arcgis.com/sharing/rest/generateToken"
    intentos = [
        {"client": "referer", "referer": "https://www.arcgis.com"},
        {"client": "requestip"},
    ]
    ultimo_error = ""
    for extra in intentos:
        datos = {"username": usuario, "password": clave, "expiration": 60, "f": "json", **extra}
        r = requests.post(url, data=datos, timeout=30).json()
        if "token" in r:
            return r["token"]
        ultimo_error = r.get("error", {}).get("message", str(r))
    raise RuntimeError("ArcGIS no aceptó el usuario o la contraseña guardados en Secrets "
                       f"({ultimo_error}).")


@st.cache_data(ttl=300, show_spinner="Trayendo datos de ArcGIS…")
def cargar_desde_arcgis(url_capa: str, token: str = "") -> pd.DataFrame:
    """Lee todos los registros de una capa de ArcGIS (FeatureServer/0).
    Consultar una capa no gasta créditos de ArcGIS Online."""
    url = url_capa.strip().rstrip("/")
    if not url.split("/")[-1].isdigit():
        url += "/0"
    base = {"f": "json"}
    if token:
        base["token"] = token

    info = requests.get(url, params=base, timeout=30).json()
    if "error" in info:
        raise RuntimeError(info["error"].get("message", str(info["error"])))
    campos = info.get("fields", [])
    alias = {f["name"]: f.get("alias") or f["name"] for f in campos}
    campos_fecha = {f["name"] for f in campos if f.get("type") == "esriFieldTypeDate"}

    filas, offset, paso = [], 0, int(info.get("maxRecordCount", 1000) or 1000)
    while True:
        params = dict(base, where="1=1", outFields="*", returnGeometry="true",
                      outSR=4326, resultOffset=offset, resultRecordCount=paso)
        data = requests.get(url + "/query", params=params, timeout=60).json()
        if "error" in data:
            raise RuntimeError(data["error"].get("message", str(data["error"])))
        for f in data.get("features", []):
            fila = dict(f.get("attributes", {}))
            geo = f.get("geometry") or {}
            if "x" in geo and "y" in geo:
                fila["lon"], fila["lat"] = geo["x"], geo["y"]
            filas.append(fila)
        if not data.get("exceededTransferLimit") or not data.get("features"):
            break
        offset += paso

    df = pd.DataFrame(filas)
    for c in campos_fecha & set(df.columns):  # fechas vienen en milisegundos (UTC)
        df[c] = (pd.to_datetime(df[c], unit="ms", utc=True)
                 .dt.tz_convert("America/Bogota").dt.tz_localize(None))
    # Usar el texto de la pregunta como nombre de columna (más fácil de leer)
    nuevos = {}
    for c in df.columns:
        a = alias.get(c, c)
        nuevos[c] = a if a not in nuevos.values() else c
    return df.rename(columns=nuevos)


def cargar_archivo(archivo) -> pd.DataFrame:
    nombre = archivo.name.lower()
    if nombre.endswith((".xlsx", ".xls")):
        return pd.read_excel(archivo)
    for enc in ("utf-8-sig", "latin-1"):
        try:
            archivo.seek(0)
            return pd.read_csv(archivo, encoding=enc)
        except UnicodeDecodeError:
            continue
    raise RuntimeError("No pude leer el archivo.")


def leer_fechas(serie: pd.Series) -> pd.Series:
    """Convierte fechas sin confundir día/mes.
    Survey123 exporta en formato mes/día (12/5/2026 3:00:00 PM); Excel en Colombia usa día/mes."""
    if serie is None:
        return None
    if pd.api.types.is_datetime64_any_dtype(serie):
        return serie
    texto = serie.dropna().astype(str).str.strip()
    partes = texto.str.extract(r"^(\d{1,2})[/-](\d{1,2})[/-]\d{2,4}")
    dia_primero = True
    if not partes.dropna().empty:
        p1 = pd.to_numeric(partes[0], errors="coerce")
        p2 = pd.to_numeric(partes[1], errors="coerce")
        if (p1 > 12).any():
            dia_primero = True
        elif (p2 > 12).any():
            dia_primero = False
        else:
            dia_primero = not texto.str.contains("AM|PM", case=False).any()
    return pd.to_datetime(serie, errors="coerce", dayfirst=dia_primero, format="mixed")


def preparar_datos(df: pd.DataFrame, mapa: dict, tabla_esp: pd.DataFrame) -> pd.DataFrame:
    """Deja los datos limpios: una fila por punto con Especialista, Subgerente, Mes, Segmento…"""
    out = pd.DataFrame(index=df.index)
    for clave, col in mapa.items():
        if col:
            out[NOMBRES_BONITOS[clave]] = df[col]
    for c in ("lat", "lon"):
        if c in df.columns:
            out[c] = df[c]
    if "lat" not in out.columns and {"x", "y"} <= set(df.columns):  # CSV de Survey123 trae x / y
        out["lon"], out["lat"] = df["x"], df["y"]

    # Fecha: la de la pregunta; si está vacía, la de envío automática
    fecha = leer_fechas(out["Fecha de visita"]) if "Fecha de visita" in out.columns else None
    if "Fecha de envío (automática)" in out.columns:
        envio = leer_fechas(out["Fecha de envío (automática)"])
        fecha = envio if fecha is None else fecha.fillna(envio)
    out["Fecha de visita"] = fecha
    out["Mes"] = out["Fecha de visita"].dt.to_period("M").dt.to_timestamp()

    # Especialista: corregir mayúsculas / tildes para que coincida con la lista
    lista = {normalizar(n): n for n in tabla_esp["Especialista"]}
    sub = dict(zip(tabla_esp["Especialista"], tabla_esp["Subgerente"]))
    original = out.get("Especialista", pd.Series("", index=out.index)).fillna("").astype(str)
    out["Especialista"] = original.map(lambda x: lista.get(normalizar(x), x.strip()))
    out["Subgerente"] = out["Especialista"].map(sub).fillna("Sin subgerente")
    out["Especialista reconocido"] = out["Especialista"].isin(sub.keys())

    seg = out.get("Segmento", pd.Series("", index=out.index)).fillna("").astype(str).str.strip()
    seg_norm = {normalizar(s): s for s in SEGMENTOS}
    out["Segmento"] = seg.map(lambda s: seg_norm.get(normalizar(s), "Otro / sin segmento"))
    return out


def calcular_ritmo(mes: pd.Timestamp) -> float:
    """Qué parte del mes ya pasó (1.0 si el mes ya terminó)."""
    hoy = date.today()
    if (mes.year, mes.month) < (hoy.year, hoy.month):
        return 1.0
    if (mes.year, mes.month) > (hoy.year, hoy.month):
        return 0.0
    dias = calendar.monthrange(mes.year, mes.month)[1]
    return hoy.day / dias


def semaforo(hechos, meta, esperado, mes_cerrado):
    if hechos >= meta:
        return "✅ Cumplió"
    if mes_cerrado:
        return "🔴 No cumplió"
    if hechos >= esperado:
        return "🟢 Al día"
    if hechos >= 0.7 * esperado:
        return "🟡 Un poco atrasado"
    return "🔴 Atrasado"


def tabla_avance(datos_mes: pd.DataFrame, tabla_esp: pd.DataFrame, ritmo: float) -> pd.DataFrame:
    filas = []
    for _, e in tabla_esp.iterrows():
        d = datos_mes[datos_mes["Especialista"] == e["Especialista"]]
        hechos = len(d)
        meta = int(e["Meta"])
        esperado = round(meta * ritmo, 1)
        fila = {
            "Especialista": e["Especialista"],
            "Subgerente": e["Subgerente"],
            "Meta": meta,
            "Puntos hechos": hechos,
            "Faltan": max(0, meta - hechos),
            "% cumplimiento": hechos / meta if meta else 0,
            "Deberían llevar hoy": esperado,
            "Estado": semaforo(hechos, meta, esperado, ritmo >= 1.0),
        }
        for s in SEGMENTOS + ["Otro / sin segmento"]:
            n = int((d["Segmento"] == s).sum())
            fila[s] = n
        for s in SEGMENTOS:
            fila[f"% {s}"] = fila[s] / hechos if hechos else 0
        filas.append(fila)
    return pd.DataFrame(filas)


def tabla_subgerente(avance: pd.DataFrame) -> pd.DataFrame:
    cols = ["Meta", "Puntos hechos", "Faltan"] + SEGMENTOS + ["Otro / sin segmento"]
    g = avance.groupby("Subgerente")[cols].sum()
    g.insert(0, "# Especialistas", avance.groupby("Subgerente").size())
    g.insert(4, "% cumplimiento", g["Puntos hechos"] / g["Meta"])
    g["# que ya cumplieron"] = avance[avance["Puntos hechos"] >= avance["Meta"]].groupby("Subgerente").size()
    g["# que ya cumplieron"] = g["# que ya cumplieron"].fillna(0).astype(int)
    for s in SEGMENTOS:
        g[f"% {s}"] = (g[s] / g["Puntos hechos"]).fillna(0)
    return g.reset_index()


def historico(datos: pd.DataFrame, tabla_esp: pd.DataFrame) -> pd.DataFrame:
    """Tabla larga mes × especialista (ideal para Power BI)."""
    meses = sorted(datos["Mes"].dropna().unique())
    filas = []
    for m in meses:
        m = pd.Timestamp(m)
        av = tabla_avance(datos[datos["Mes"] == m], tabla_esp, calcular_ritmo(m))
        av.insert(0, "Mes", m)
        filas.append(av)
    return pd.concat(filas, ignore_index=True) if filas else pd.DataFrame()


def excel_para_powerbi(datos, avance, subg, hist, tabla_esp, mes) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        visitas = datos.drop(columns=["Especialista reconocido"], errors="ignore").copy()
        visitas.to_excel(xw, sheet_name="Visitas", index=False)
        avance.to_excel(xw, sheet_name="Avance_mes", index=False)
        subg.to_excel(xw, sheet_name="Resumen_subgerente", index=False)
        hist.to_excel(xw, sheet_name="Historico_mensual", index=False)
        tabla_esp.to_excel(xw, sheet_name="Especialistas", index=False)
        pd.DataFrame({"Dato": ["Mes del avance", "Generado el"],
                      "Valor": [mes.strftime("%Y-%m"), datetime.now().strftime("%Y-%m-%d %H:%M")]}
                     ).to_excel(xw, sheet_name="Info", index=False)
        # formato sencillo
        from openpyxl.styles import Font, PatternFill
        for ws in xw.book.worksheets:
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="C8102E")
            for col in ws.columns:
                largo = max(len(str(c.value or "")) for c in col[:200])
                ws.column_dimensions[col[0].column_letter].width = min(max(10, largo + 2), 40)
                titulo = str(col[0].value or "")
                for c in col[1:]:
                    if titulo.startswith("%"):
                        c.number_format = "0%"
                    elif titulo in ("Mes",):
                        c.number_format = "mmm-yyyy"
                    elif "Fecha" in titulo:
                        c.number_format = "dd/mm/yyyy"
                    elif "Cánon" in titulo:
                        c.number_format = "$#,##0"
            ws.freeze_panes = "A2"
    return buf.getvalue()


def secreto(nombre: str) -> str:
    """Lee un dato guardado en .streamlit/secrets.toml (si existe)."""
    try:
        return str(st.secrets.get(nombre, ""))
    except Exception:  # noqa: BLE001  (no hay archivo de secretos)
        return ""


def nombre_mes(m: pd.Timestamp) -> str:
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
             "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    return f"{meses[m.month - 1].capitalize()} {m.year}"


# ---------------------------------------------------------------------------
# 3. PANTALLA
# ---------------------------------------------------------------------------
st.set_page_config(page_title="Visitas Especialistas OXXO", page_icon="📍", layout="wide")
st.markdown(f"<h2 style='color:{COLOR_OXXO};margin-bottom:0'>📍 Seguimiento de visitas – Especialistas</h2>",
            unsafe_allow_html=True)
st.caption("Expansión OXXO · Meta mensual de puntos por especialista")

# ---- Clave de entrada (se define en Secrets como CLAVE_APP) ----
CLAVE_APP = secreto("CLAVE_APP")
if CLAVE_APP and not st.session_state.get("entro", False):
    with st.form("entrada"):
        st.write("🔒 Esta app es solo para el equipo de Expansión.")
        intento = st.text_input("Clave de la app", type="password")
        if st.form_submit_button("Entrar"):
            if intento == CLAVE_APP:
                st.session_state["entro"] = True
                st.rerun()
            else:
                st.error("Clave incorrecta.")
    st.stop()

# ---- Barra lateral: de dónde salen los datos ----
with st.sidebar:
    st.header("1. Datos")
    origen = st.radio("¿De dónde traigo las visitas?",
                      ["Directo de ArcGIS", "Subir archivo (CSV o Excel)"])
    df_crudo = None
    if origen == "Directo de ArcGIS":
        url = secreto("URL_CAPA") or URL_CAPA_DEFECTO
        usuario, clave = secreto("ARCGIS_USUARIO"), secreto("ARCGIS_CLAVE")
        if usuario and clave:
            st.caption("🔗 Conectada a la encuesta de ArcGIS. Los datos se actualizan solos cada 5 minutos.")
        else:  # si no están en Secrets, se piden aquí
            usuario = st.text_input("Usuario ArcGIS")
            clave = st.text_input("Contraseña ArcGIS", type="password")
        if st.button("🔄 Actualizar ahora", width="stretch"):
            cargar_desde_arcgis.clear()
        if usuario and clave:
            try:
                df_crudo = cargar_desde_arcgis(url, pedir_token(usuario, clave))
            except Exception as e:  # noqa: BLE001
                pedir_token.clear()
                st.error(f"No pude leer la encuesta: {e}")
    else:
        archivo = st.file_uploader("Archivo exportado de Survey123", type=["csv", "xlsx", "xls"])
        if archivo:
            try:
                df_crudo = cargar_archivo(archivo)
            except Exception as e:  # noqa: BLE001
                st.error(str(e))

    st.header("2. Especialistas y meta")
    meta_general = st.number_input("Meta mensual por especialista", min_value=1, value=META_DEFECTO, step=1)
    with st.expander("Ver / cambiar lista de especialistas"):
        base_esp = pd.DataFrame(ESPECIALISTAS, columns=["Especialista", "Subgerente"])
        base_esp["Meta"] = meta_general
        tabla_esp = st.data_editor(base_esp, num_rows="dynamic", width="stretch",
                                   hide_index=True, key=f"esp_{meta_general}")
    tabla_esp = tabla_esp.dropna(subset=["Especialista"])
    tabla_esp = tabla_esp[tabla_esp["Especialista"].astype(str).str.strip() != ""]
    tabla_esp["Meta"] = pd.to_numeric(tabla_esp["Meta"], errors="coerce").fillna(meta_general).astype(int)

if df_crudo is not None and df_crudo.empty:
    st.info("✅ Me conecté, pero la encuesta todavía no tiene respuestas. Cuando los especialistas "
            "empiecen a enviar visitas, aparecerán aquí (botón 🔄 Actualizar datos).")
    st.stop()
if df_crudo is None:
    st.info("👈 Para empezar, conecta la capa de ArcGIS o sube el archivo exportado de Survey123.")
    st.stop()

# ---- Encontrar columnas ----
mapa = {k: buscar_columna(df_crudo.columns, v) for k, v in COLUMNAS_BUSCADAS.items()}

with st.sidebar.expander("3. Revisar columnas (solo si algo sale raro)"):
    opciones = ["(no tiene)"] + list(df_crudo.columns)
    for k in mapa:
        actual = mapa[k] if mapa[k] in df_crudo.columns else "(no tiene)"
        elegido = st.selectbox(NOMBRES_BONITOS[k], opciones, index=opciones.index(actual), key=f"col_{k}")
        mapa[k] = None if elegido == "(no tiene)" else elegido

if not mapa["especialista"]:
    st.error("El archivo no tiene la columna **Especialista**. Revisa que la encuesta tenga esa pregunta, "
             "o elige la columna en la barra lateral (paso 3).")
    st.stop()
if not mapa["fecha"] and not mapa["fecha_envio"]:
    st.error("No encontré ninguna fecha. Elige la columna de fecha en la barra lateral (paso 3).")
    st.stop()

datos = preparar_datos(df_crudo, mapa, tabla_esp)
datos = datos.dropna(subset=["Mes"])
if datos.empty:
    st.warning("Hay registros, pero ninguno tiene fecha válida.")
    st.stop()

# ---- Filtros ----
meses = sorted(datos["Mes"].unique(), reverse=True)
hoy_mes = pd.Timestamp(date.today().replace(day=1))
if hoy_mes not in meses:
    meses = [hoy_mes] + meses
with st.sidebar:
    st.header("4. Filtros")
    mes = st.selectbox("Mes", meses, format_func=nombre_mes)
    subs = sorted(tabla_esp["Subgerente"].dropna().unique())
    subs_sel = st.multiselect("Subgerente", subs, default=subs)

mes = pd.Timestamp(mes)
ritmo = calcular_ritmo(mes)
esp_filtro = tabla_esp[tabla_esp["Subgerente"].isin(subs_sel)]
datos_mes = datos[(datos["Mes"] == mes) & (datos["Subgerente"].isin(subs_sel))]
avance = tabla_avance(datos_mes, esp_filtro, ritmo)
subg = tabla_subgerente(avance) if not avance.empty else pd.DataFrame()

# Avisos de calidad de datos
desconocidos = datos[(datos["Mes"] == mes) & (~datos["Especialista reconocido"])]
if len(desconocidos):
    nombres = ", ".join(sorted(set(desconocidos["Especialista"].replace("", "(vacío)"))))
    st.warning(f"⚠️ {len(desconocidos)} punto(s) de {nombre_mes(mes)} tienen un especialista que no está "
               f"en la lista y **no se están contando**: {nombres}. Agrégalo en la barra lateral (paso 2).")

# ---------------------------------------------------------------------------
# 4. INDICADORES
# ---------------------------------------------------------------------------
total_meta = int(avance["Meta"].sum())
total_hechos = int(avance["Puntos hechos"].sum())
cumplieron = int((avance["Puntos hechos"] >= avance["Meta"]).sum())
atrasados = int(avance["Estado"].str.contains("🔴").sum())

texto_ritmo = ("mes cerrado" if ritmo >= 1 else
               f"van {int(round(ritmo * 100))}% de los días del mes")
st.markdown(f"#### {nombre_mes(mes)} · <span style='color:#777;font-weight:400'>{texto_ritmo}</span>",
            unsafe_allow_html=True)

pct_equipo = total_hechos / total_meta if total_meta else 0
tarjetas = [
    ("Puntos hechos", f"{total_hechos}", f"de {total_meta} de meta", COLOR_OXXO),
    ("Avance del equipo", f"{pct_equipo:.0%}", "de la meta del mes", COLOR_OXXO),
    ("Faltan", f"{int(avance['Faltan'].sum())}", "puntos para la meta", "#555"),
    ("Ya cumplieron", f"{cumplieron} de {len(avance)}", "especialistas", "#3A9D5D"),
    ("Atrasados", f"{atrasados}", "especialistas", "#C8102E" if atrasados else "#3A9D5D"),
]
html = "<div style='display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:6px 0 18px'>"
for titulo, valor, sub, color in tarjetas:
    html += (f"<div style='border:1px solid #e6e6e6;border-radius:10px;padding:12px 14px;"
             f"border-top:4px solid {color};background:#fff'>"
             f"<div style='font-size:0.85rem;color:#666'>{titulo}</div>"
             f"<div style='font-size:1.8rem;font-weight:700;color:{color};line-height:1.2'>{valor}</div>"
             f"<div style='font-size:0.8rem;color:#999'>{sub}</div></div>")
st.markdown(html + "</div>", unsafe_allow_html=True)

tabs = st.tabs(["👤 Por especialista", "👥 Por subgerente", "🏷️ Segmentos",
                "🔎 Info de los puntos", "📋 Datos", "⬇️ Descargar Excel"])

# ---- Por especialista ----
with tabs[0]:
    st.markdown("**Avance de cada especialista frente a la meta**")
    orden = avance.sort_values(["Puntos hechos", "Especialista"], ascending=[True, False])
    tope = max(int(orden["Meta"].max()), int(orden["Puntos hechos"].max())) * 1.25
    colores = [("#3A9D5D" if ("✅" in e or "🟢" in e) else "#F2A900" if "🟡" in e else COLOR_OXXO)
               for e in orden["Estado"]]
    fig = go.Figure()
    fig.add_bar(y=orden["Especialista"], x=orden["Meta"], orientation="h",  # fondo gris = meta
                marker_color="#EEEEEE", hoverinfo="skip", showlegend=False, width=0.7)
    fig.add_bar(y=orden["Especialista"], x=orden["Puntos hechos"], orientation="h",
                marker_color=colores, showlegend=False, width=0.7,
                customdata=orden[["Meta", "Faltan"]],
                hovertemplate="%{y}<br>%{x} de %{customdata[0]} · faltan %{customdata[1]}<extra></extra>")
    fig.add_scatter(y=orden["Especialista"], x=orden["Meta"], mode="text", showlegend=False,
                    text=[f"  {h} / {m}  ·  faltan {f}" for h, m, f in
                          zip(orden["Puntos hechos"], orden["Meta"], orden["Faltan"])],
                    textposition="middle right", textfont=dict(size=12, color="#444"), hoverinfo="skip")
    if 0 < ritmo < 1:
        esperado = float(orden["Meta"].max()) * ritmo
        fig.add_vline(x=esperado, line=dict(color="#2E6DB4", width=2, dash="dot"))
        fig.add_annotation(x=esperado, y=1.0, yref="paper", yanchor="bottom", showarrow=False,
                           text=f"Hoy deberían llevar ~{esperado:.0f}", font=dict(color="#2E6DB4", size=12))
    fig.update_layout(barmode="overlay", height=34 * len(orden) + 90, plot_bgcolor="white",
                      margin=dict(l=10, r=10, t=30, b=10), bargap=0.3,
                      xaxis=dict(range=[0, tope], showgrid=False, visible=False),
                      yaxis=dict(tickfont=dict(size=13)))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption("Barra gris = meta. Color: 🟢 al día o cumplió · 🟡 un poco atrasado · 🔴 atrasado. "
               "La línea azul punteada es lo que deberían llevar hoy según los días que van del mes.")

    mostrar = ["Estado", "Especialista", "Subgerente", "Puntos hechos", "Meta", "Faltan",
               "% cumplimiento", "Deberían llevar hoy"] + SEGMENTOS
    tabla_ver = avance.sort_values(["% cumplimiento"], ascending=False)[mostrar].copy()
    tabla_ver["% cumplimiento"] = (tabla_ver["% cumplimiento"] * 100).round().astype(int)
    tabla_ver["Deberían llevar hoy"] = tabla_ver["Deberían llevar hoy"].round().astype(int)
    st.dataframe(
        tabla_ver, hide_index=True, width="stretch",
        column_config={"% cumplimiento": st.column_config.ProgressColumn(
            "% cumplimiento", format="%d%%", min_value=0, max_value=100)})
    st.caption("🟢 Al día = lleva al menos lo que debería según los días que van del mes. "
               "🟡 Un poco atrasado = entre 70% y 100% de lo esperado. 🔴 Atrasado = menos de 70%.")

# ---- Por subgerente ----
with tabs[1]:
    if subg.empty:
        st.info("No hay datos.")
    else:
        c1, c2 = st.columns(2)
        f = px.bar(subg, x="Subgerente", y=["Puntos hechos", "Faltan"], barmode="stack",
                   color_discrete_map={"Puntos hechos": COLOR_OXXO, "Faltan": "#D9D9D9"},
                   title="Avance del equipo vs. meta")
        f.update_layout(legend=dict(orientation="h", y=-0.15, title=""), yaxis_title="Puntos")
        c1.plotly_chart(f, width="stretch", config={"displayModeBar": False})
        largo = subg.melt(id_vars="Subgerente", value_vars=SEGMENTOS + ["Otro / sin segmento"],
                          var_name="Segmento", value_name="Puntos")
        f = px.bar(largo, x="Subgerente", y="Puntos", color="Segmento", barmode="stack",
                   color_discrete_map=COLORES_SEGMENTO, title="Puntos por segmento")
        f.update_layout(legend=dict(orientation="h", y=-0.15, title=""))
        c2.plotly_chart(f, width="stretch", config={"displayModeBar": False})
        st.dataframe(subg.assign(**{c: subg[c] * 100 for c in subg.columns if c.startswith("%")}), hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(format="%.0f%%")
                                    for c in subg.columns if c.startswith("%")})

# ---- Segmentos ----
with tabs[2]:
    if datos_mes.empty:
        st.info("Todavía no hay puntos este mes.")
    else:
        c1, c2 = st.columns([1, 2])
        conteo = datos_mes["Segmento"].value_counts().reset_index()
        conteo.columns = ["Segmento", "Puntos"]
        c1.plotly_chart(px.pie(conteo, names="Segmento", values="Puntos", hole=0.5,
                               color="Segmento", color_discrete_map=COLORES_SEGMENTO,
                               title="Mezcla de segmentos"), width="stretch", config={"displayModeBar": False})
        largo = avance.melt(id_vars="Especialista", value_vars=SEGMENTOS + ["Otro / sin segmento"],
                            var_name="Segmento", value_name="Puntos")
        largo = largo[largo["Puntos"] > 0]
        c2.plotly_chart(px.bar(largo, y="Especialista", x="Puntos", color="Segmento", orientation="h",
                               color_discrete_map=COLORES_SEGMENTO, title="Segmentos por especialista",
                               height=40 * avance["Especialista"].nunique() + 120),
                        width="stretch", config={"displayModeBar": False})
        tabla_pct = avance[["Especialista", "Puntos hechos"] + [f"% {s}" for s in SEGMENTOS]]
        tabla_pct = tabla_pct.assign(**{f"% {s}": tabla_pct[f"% {s}"] * 100 for s in SEGMENTOS})
        st.dataframe(tabla_pct, hide_index=True, width="stretch",
                     column_config={f"% {s}": st.column_config.NumberColumn(format="%.0f%%")
                                    for s in SEGMENTOS})

# ---- Info de los puntos ----
with tabs[3]:
    if datos_mes.empty:
        st.info("Todavía no hay puntos este mes.")
    else:
        c1, c2, c3 = st.columns(3)
        for caja, col, titulo in [(c1, "Estado", "Estado del inmueble"),
                                  (c2, "Tipo de inmueble", "Tipo de inmueble"),
                                  (c3, "Estrato", "Estrato")]:
            if col in datos_mes.columns:
                v = datos_mes[col].fillna("Sin dato").astype(str).value_counts().reset_index()
                v.columns = [col, "Puntos"]
                caja.plotly_chart(px.bar(v, x=col, y="Puntos", title=titulo,
                                         color_discrete_sequence=[COLOR_OXXO]), width="stretch", config={"displayModeBar": False})
        c1, c2 = st.columns(2)
        if "UPZ" in datos_mes.columns:
            v = datos_mes["UPZ"].fillna("Sin dato").value_counts().head(10).reset_index()
            v.columns = ["UPZ", "Puntos"]
            c1.plotly_chart(px.bar(v.sort_values("Puntos"), y="UPZ", x="Puntos", orientation="h",
                                   title="Top 10 UPZ con más puntos",
                                   color_discrete_sequence=[COLOR_OXXO]), width="stretch", config={"displayModeBar": False})
        if {"Cánon Propuesto", "Cánon Oxxo"} <= set(datos_mes.columns):
            cc = datos_mes.copy()
            for c in ("Cánon Propuesto", "Cánon Oxxo"):
                cc[c] = pd.to_numeric(cc[c], errors="coerce")
            prom = cc.groupby("Segmento")[["Cánon Propuesto", "Cánon Oxxo"]].mean().reset_index()
            prom = prom.melt(id_vars="Segmento", var_name="Canon", value_name="Promedio")
            c2.plotly_chart(px.bar(prom, x="Segmento", y="Promedio", color="Canon", barmode="group",
                                   title="Canon promedio: propuesto vs. OXXO",
                                   color_discrete_sequence=["#9E9E9E", COLOR_OXXO]),
                            width="stretch", config={"displayModeBar": False})
        semanal = datos_mes.groupby(datos_mes["Fecha de visita"].dt.to_period("W").dt.start_time).size()
        semanal = semanal.reset_index()
        semanal.columns = ["Semana", "Puntos"]
        st.plotly_chart(px.line(semanal, x="Semana", y="Puntos", markers=True,
                                title="Puntos por semana", color_discrete_sequence=[COLOR_OXXO]),
                        width="stretch", config={"displayModeBar": False})
        if {"lat", "lon"} <= set(datos_mes.columns):
            mapa_df = datos_mes.dropna(subset=["lat", "lon"])
            if len(mapa_df):
                st.markdown("**Mapa de puntos visitados**")
                st.map(mapa_df, latitude="lat", longitude="lon", size=20, color=COLOR_OXXO)

# ---- Datos ----
with tabs[4]:
    st.caption(f"{len(datos_mes)} puntos en {nombre_mes(mes)}")
    st.dataframe(datos_mes.drop(columns=["Especialista reconocido", "lat", "lon"], errors="ignore"),
                 hide_index=True, width="stretch")

# ---- Descargar ----
with tabs[5]:
    st.markdown("Descarga un Excel organizado para **Power BI** con estas hojas:\n"
                "- **Visitas**: todos los puntos (con Mes y Subgerente)\n"
                f"- **Avance_mes**: avance de cada especialista en {nombre_mes(mes)}\n"
                "- **Resumen_subgerente**\n"
                "- **Historico_mensual**: avance de todos los meses (una fila por especialista y mes)\n"
                "- **Especialistas**: lista con subgerente y meta")
    hist = historico(datos, tabla_esp)
    xlsx = excel_para_powerbi(datos, avance, subg, hist, tabla_esp, mes)
    st.download_button("⬇️ Descargar Excel", data=xlsx,
                       file_name=f"Visitas_especialistas_{mes.strftime('%Y_%m')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary", width="stretch")
