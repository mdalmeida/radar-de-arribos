#!/usr/bin/env python3
"""Alertas de calle: lluvia por empezar, paros anunciados y cortes de subte.

La idea es avisar los momentos en que mucha gente se queda sin transporte
y sale a buscar un auto. Manda los avisos por ntfy (como radar.py) y escribe
public/alertas.json para la página.

Fuentes (gratis):
  - Lluvia: Open-Meteo (pronóstico cada 15 min), sin clave.
  - Paros: titulares de Google News (RSS) filtrados por palabras. No hay
    ninguna fuente oficial de paros: el aviso lleva el link a la nota.
  - Subte: API de Transporte de la Ciudad (alertas del subte). Necesita
    clave gratis: SUBTE_CLIENT_ID y SUBTE_CLIENT_SECRET. Sin clave, se saltea.

Variables de entorno:
  NTFY_TOPIC, NTFY_SERVER, DRY_RUN=1  igual que radar.py
  ALERTAS_FILE   salida (por defecto public/alertas.json)
  OTROS_FILE     eventos ya generados por otros.py (por defecto public/otros.json)
  STATE_FILE     estado (por defecto state/alertas.json)
  NOW            para pruebas, ej. 2026-12-20T18:10
  FIXTURES       carpeta con lluvia.json / paros.xml / subte.json para pruebas
"""
import html
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# ---------------------------------------------------------------- ajustes
# Lluvia: punto medio de la Ciudad (Almagro).
RAIN_LAT, RAIN_LON = -34.61, -58.42
RAIN_LEAD_MIN = 60          # avisar si empieza dentro de esta cantidad de minutos
RAIN_MM_15 = 0.3            # mm en 15 min para contar como "llueve" (llovizna no)
RAIN_FUERTE_MM_15 = 2.0     # mm en 15 min para decir "fuerte"
RAIN_PAUSA_H = 3            # después de un aviso, no repetir por estas horas
RAIN_EVENTO_MIN = 45        # una salida de evento a menos de esto del inicio de la lluvia se menciona

# Paros: noticias de las últimas horas.
PAROS_HORAS = 30
PAROS_REPETIR_H = 12        # el mismo tipo de paro no se vuelve a avisar en estas horas
PAROS_QUERY = '(paro OR huelga OR "medida de fuerza") (colectivos OR UTA OR trenes OR "La Fraternidad" OR subte OR metrodelegados OR "paro general")'
MODOS = [  # (clave, nombre, palabras sin tildes)
    ("colectivos", "colectivos", ("colectivo", "uta", "bondi")),
    ("trenes", "trenes", ("tren", "fraternidad", "ferroviari", "roca", "sarmiento", "mitre", "san martin", "belgrano")),
    ("subte", "subte", ("subte", "metrodelegad", "emova")),
    ("general", "paro general", ("paro general", "cgt")),
]
# Titulares que hablan de un paro que NO va (se levantó, conciliación, etc.).
NO_VA = ("levant", "conciliacion obligatoria", "no habra paro", "sin paro", "suspend", "desactiv", "posterg")

SUBTE_URL = "https://apitransporte.buenosaires.gob.ar/subtes/serviceAlerts?json=1&client_id={id}&client_secret={secret}"
# Alertas del subte que son de largo plazo (obras, estaciones cerradas por meses): no se avisan.
SUBTE_IGNORAR = ("obra", "renovacion", "remodelacion", "ascensor", "escalera")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def sin_tildes(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def iso(dt):
    return dt.isoformat(timespec="minutes") if dt else None


def hm(dt):
    return dt.strftime("%H:%M")


def get(url, fixture=None):
    fx = os.environ.get("FIXTURES")
    if fx and fixture:
        with open(os.path.join(fx, fixture), "rb") as f:
            return f.read()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "es-AR,es;q=0.9"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()


class Notifier:
    def __init__(self):
        self.topic = os.environ.get("NTFY_TOPIC", "").strip()
        self.server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
        self.dry = os.environ.get("DRY_RUN") == "1"
        self.sent = 0
        if not self.topic and not self.dry:
            raise SystemExit("Falta NTFY_TOPIC (cargalo como secreto del repo).")

    def send(self, title, message, priority=3, tags=None, click=None):
        self.sent += 1
        if self.dry:
            print(f"\n[{priority}] {title}\n{message}\n{('link: ' + click) if click else ''}")
            return
        data = {"topic": self.topic, "title": title, "message": message,
                "priority": priority, "tags": tags or []}
        if click:
            data["click"] = click
        req = urllib.request.Request(self.server, data=json.dumps(data).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()


# ------------------------------------------------------------------ lluvia
def check_lluvia(now, st, ntfy, out):
    url = ("https://api.open-meteo.com/v1/forecast?latitude={}&longitude={}"
           "&minutely_15=precipitation&past_minutely_15=2&forecast_minutely_15=12"
           "&timezone=America%2FArgentina%2FBuenos_Aires").format(RAIN_LAT, RAIN_LON)
    j = json.loads(get(url, "lluvia.json"))
    m = j["minutely_15"]
    slots = [(datetime.fromisoformat(t).replace(tzinfo=TZ), p or 0.0) for t, p in zip(m["time"], m["precipitation"])]
    # Open-Meteo marca cada valor al final de su cuarto de hora.
    ahora = [p for t, p in slots if now - timedelta(minutes=30) < t <= now + timedelta(minutes=15)]
    llueve_ya = any(p >= RAIN_MM_15 for p in ahora)
    prox = [(t, p) for t, p in slots if now + timedelta(minutes=15) < t <= now + timedelta(minutes=RAIN_LEAD_MIN + 15)]
    empieza = next((t - timedelta(minutes=15) for t, p in prox if p >= RAIN_MM_15), None)
    maxmm = max([p for _, p in prox] + [0.0])
    hasta = None
    if empieza or llueve_ya:
        for t, p in slots:
            if t > now and p < RAIN_MM_15 and (empieza is None or t > empieza):
                hasta = t - timedelta(minutes=15)
                break
    out["lluvia"] = {"llueve_ya": llueve_ya, "empieza": iso(empieza), "hasta": iso(hasta),
                     "fuerte": maxmm >= RAIN_FUERTE_MM_15, "mm_max_15": round(maxmm, 1)}

    if llueve_ya or not empieza:
        return
    ultimo = st.get("lluvia_avisada")
    if ultimo and now.timestamp() - ultimo < RAIN_PAUSA_H * 3600:
        return
    st["lluvia_avisada"] = now.timestamp()
    falta = max(0, round((empieza - now).total_seconds() / 60 / 5) * 5)
    fuerte = " fuerte" if maxmm >= RAIN_FUERTE_MM_15 else ""
    titulo = f"Lluvia{fuerte} en ~{falta} min ({hm(empieza)}): salí con el auto"
    lineas = ["Con lluvia la gente deja el bondi y el subte y pide auto."]
    eventos = eventos_cerca(empieza, hasta)
    if eventos:
        titulo = f"Lluvia{fuerte} ~{hm(empieza)} + salida de {eventos[0]['titulo'][:40]}"
        lineas = ["Lluvia justo cuando sale la gente de:"] + [
            f"· {e['titulo']} ({e.get('sitio', '')}) sale ~{hm(datetime.fromisoformat(e['salida_gente']))}" for e in eventos[:3]]
        out["lluvia"]["eventos"] = [{"titulo": e["titulo"], "sitio": e.get("sitio"), "salida_gente": e["salida_gente"]} for e in eventos[:3]]
    if hasta:
        lineas.append(f"Pronóstico: hasta ~{hm(hasta)}.")
    ntfy.send(titulo, "\n".join(lineas), 4 if (fuerte or eventos) else 3, ["umbrella"])


def eventos_cerca(empieza, hasta):
    path = os.environ.get("OTROS_FILE", "public/otros.json")
    try:
        with open(path, encoding="utf-8") as f:
            items = json.load(f).get("items") or []
    except (OSError, ValueError):
        return []
    fin = (hasta or empieza + timedelta(hours=1)) + timedelta(minutes=RAIN_EVENTO_MIN)
    ini = empieza - timedelta(minutes=RAIN_EVENTO_MIN)
    out = []
    for e in items:
        try:
            s = datetime.fromisoformat(e["salida_gente"])
        except (KeyError, TypeError, ValueError):
            continue
        if ini <= s <= fin and e.get("tipo") in ("futbol", "evento"):
            out.append(e)
    out.sort(key=lambda e: -(e.get("capacidad") or e.get("pasajeros_est") or 0))
    return out


# ------------------------------------------------------------------ paros
def check_paros(now, st, ntfy, out):
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(PAROS_QUERY + " when:2d")
           + "&hl=es-419&gl=AR&ceid=AR:es-419")
    root = ET.fromstring(get(url, "paros.xml"))
    notas = []
    for it in root.iter("item"):
        titulo = html.unescape(it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        fuente = (it.findtext("source") or "").strip()
        try:
            fecha = parsedate_to_datetime(it.findtext("pubDate")).astimezone(TZ)
        except (TypeError, ValueError):
            continue
        if now - fecha > timedelta(hours=PAROS_HORAS) or fecha > now + timedelta(hours=1):
            continue
        # Google pone " - Medio" al final del título.
        if fuente and titulo.endswith(" - " + fuente):
            titulo = titulo[: -len(fuente) - 3]
        t = sin_tildes(titulo)
        if not re.search(r"\b(paro|huelga|medida de fuerza|retencion de tareas)\b", t):
            continue
        modo = next((k for k, _n, pal in MODOS if any(re.search(r"\b" + p, t) for p in pal)), None)
        if not modo:
            continue
        notas.append({"modo": modo, "titulo": titulo, "link": link, "fuente": fuente,
                      "fecha": iso(fecha), "no_va": any(p in t for p in NO_VA)})
    notas.sort(key=lambda n: n["fecha"], reverse=True)

    # Una línea por tipo de paro: la nota más nueva manda (si dice que se levantó, se levantó).
    resumen = []
    for k, nombre, _ in MODOS:
        de_este = [n for n in notas if n["modo"] == k]
        if not de_este:
            continue
        ultima = de_este[0]
        resumen.append({**ultima, "nombre": nombre, "notas": len(de_este)})
    out["paros"] = resumen

    avisados = st.setdefault("paros_avisados", {})
    for r in resumen:
        clave = r["modo"] + (":no_va" if r["no_va"] else "")
        prev = avisados.get(clave)
        if prev and now.timestamp() - prev < PAROS_REPETIR_H * 3600:
            continue
        if r["no_va"]:
            # Solo avisar que se levantó si antes avisamos que había paro.
            if not avisados.get(r["modo"]):
                continue
            avisados[clave] = now.timestamp()
            ntfy.send(f"Se levantaría el paro de {r['nombre']}", f"{r['titulo']}\n({r['fuente']})",
                      3, ["white_check_mark"], r["link"])
            continue
        avisados[clave] = now.timestamp()
        msg = (f"{r['titulo']}\n({r['fuente']})\n"
               "Si se confirma, mucha gente va a buscar auto: conviene salir más temprano. "
               "Tocá el aviso para leer la nota.")
        ntfy.send(f"Posible paro de {r['nombre']}", msg, 4, ["rotating_light"], r["link"])
    # Limpiar lo viejo.
    for k in list(avisados):
        if now.timestamp() - avisados[k] > 7 * 86400:
            del avisados[k]


# ------------------------------------------------------------------ subte
def _txt(obj, *keys):
    """Texto de un TranslatedString de GTFS-RT, con nombres snake o camel."""
    for k in keys:
        v = obj.get(k)
        if isinstance(v, dict):
            tr = v.get("translation") or v.get("Translation") or []
            for t in tr:
                if (t.get("language") or "es").lower().startswith("es") and t.get("text"):
                    return t["text"].strip()
            if tr and tr[0].get("text"):
                return tr[0]["text"].strip()
        elif isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def check_subte(now, st, ntfy, out):
    cid = os.environ.get("SUBTE_CLIENT_ID", "").strip()
    sec = os.environ.get("SUBTE_CLIENT_SECRET", "").strip()
    if not (cid and sec) and not os.environ.get("FIXTURES"):
        out["subte"] = None  # sin clave: la página lo muestra como "falta la clave"
        return False
    j = json.loads(get(SUBTE_URL.format(id=cid, secret=sec), "subte.json"))
    entidades = j.get("entity") or j.get("Entity") or []
    activas = []
    for e in entidades:
        a = e.get("alert") or e.get("Alert") or {}
        texto = _txt(a, "description_text", "descriptionText", "header_text", "headerText")
        if not texto:
            continue
        lineas = []
        for ie in a.get("informed_entity") or a.get("informedEntity") or []:
            r = ie.get("route_id") or ie.get("routeId") or ""
            m = re.search(r"Linea\s*([A-HP])", r, re.I) or re.search(r"^([A-HP])\b", r)
            if m and m.group(1).upper() not in lineas:
                lineas.append(m.group(1).upper())
        activas.append({"id": str(e.get("id") or e.get("Id") or texto[:60]), "lineas": lineas, "texto": texto,
                        "largo_plazo": any(p in sin_tildes(texto) for p in SUBTE_IGNORAR)})
    out["subte"] = activas

    vistas = st.setdefault("subte_vistas", {})
    nuevas = [a for a in activas if a["id"] not in vistas and not a["largo_plazo"]]
    for a in activas:
        vistas.setdefault(a["id"], now.timestamp())
    for k in list(vistas):
        if now.timestamp() - vistas[k] > 3 * 86400 and k not in {a["id"] for a in activas}:
            del vistas[k]
    if not nuevas or not st.get("subte_iniciado"):
        st["subte_iniciado"] = True  # la primera vez solo aprende lo que ya estaba
        return True
    for a in nuevas:
        lin = "Línea " + ", ".join(a["lineas"]) if a["lineas"] else "Subte"
        if sin_tildes(a["texto"]).startswith("linea"):
            lin = "Subte"
        ntfy.send(f"{lin}: problema en el servicio",
                  f"{a['texto']}\nGente varada en las estaciones: puede haber viajes cerca.", 4, ["metro"])
    return True


# -------------------------------------------------------------------- main
def main():
    ntfy = Notifier()
    now = datetime.now(TZ)
    if os.environ.get("NOW"):
        now = datetime.fromisoformat(os.environ["NOW"]).replace(tzinfo=TZ)
    path = os.environ.get("STATE_FILE", "state/alertas.json")
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    out = {"generado_en": iso(now), "lluvia": None, "paros": [], "subte": None, "fuentes": {}}
    for nombre, fn in (("lluvia", check_lluvia), ("paros", check_paros), ("subte", check_subte)):
        try:
            r = fn(now, st, ntfy, out)
            out["fuentes"][nombre] = {"ok": r is not False, "leido": iso(now), "sin_clave": r is False}
        except Exception as e:  # noqa: BLE001  una fuente rota no frena a las otras
            log(f"ERROR {nombre}: {e!r}")
            out["fuentes"][nombre] = {"ok": False, "error": str(e)[:200]}
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    dest = os.environ.get("ALERTAS_FILE", "public/alertas.json")
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    log(f"Alertas: avisos enviados {ntfy.sent}")


if __name__ == "__main__":
    main()
