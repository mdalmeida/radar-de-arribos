#!/usr/bin/env python3
"""Otros arribos para la vista: cruceros, fútbol y recitales/eventos grandes.

Escribe un JSON con el mismo formato de items que arribos.json, con lugar "OTR"
y la ubicación de cada sitio (cada evento está en un lugar distinto).

Fuentes (gratis, sin clave):
  - Cruceros: calendario de escalas del puerto de Buenos Aires en CruiseMapper.
  - Fútbol: marcadores públicos de ESPN (Liga, Copa Argentina, Libertadores, Sudamericana).
  - Recitales y eventos: agenda de Buenos Aires en Songkick (datos JSON-LD).

Para no golpear esas páginas cada 10 minutos, reusa lo que ya publicó
(rama "datos") y solo vuelve a consultar cada fuente cada algunas horas.

Variables de entorno:
  OTROS_FILE   archivo de salida (por defecto public/otros.json)
  PREV_URL     JSON publicado anterior (por defecto el de la rama datos)
  NO_CACHE=1   ignora lo publicado y consulta todo de nuevo
"""
import html
import json
import os
import re
import sys
import unicodedata
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
PREV_URL = os.environ.get(
    "PREV_URL",
    "https://raw.githubusercontent.com/mdalmeida/radar-de-arribos/datos/otros.json",
)
# Cada cuánto se vuelve a consultar cada fuente (horas).
REFRESH_H = {"crucero": 6, "futbol": 2, "evento": 6}
# Se publican los eventos cuya salida cae en esta ventana.
KEEP_BEFORE_MIN = 60
KEEP_AHEAD_H = 48
# Tope de "gente que sale" para el dibujo: un River lleno son 80.000, pero el punto
# solo tiene que decir "muchísima gente"; el número real va en el detalle.
MAX_PEOPLE = 3000

# ------------------------------------------------------------------ sitios
TERMINAL_CRUCEROS = ("Cruceros (Puerto Nuevo)", -34.5780, -58.3760)

# palabra clave (sin tildes, minúscula) -> (nombre corto, lat, lon, capacidad)
ESTADIOS = [
    ("unico", ("Estadio Único (La Plata)", -34.9136, -57.9890, 53000)),
    ("monumental", ("River (Núñez)", -34.5453, -58.4498, 84000)),
    ("mas monumental", ("River (Núñez)", -34.5453, -58.4498, 84000)),
    ("river plate", ("River (Núñez)", -34.5453, -58.4498, 84000)),
    ("bombonera", ("Boca (La Boca)", -34.6356, -58.3647, 54000)),
    ("alberto j. armando", ("Boca (La Boca)", -34.6356, -58.3647, 54000)),
    ("amalfitani", ("Vélez (Liniers)", -34.6355, -58.5206, 45000)),
    ("velez", ("Vélez (Liniers)", -34.6355, -58.5206, 45000)),
    ("nuevo gasometro", ("San Lorenzo (Bajo Flores)", -34.6522, -58.4402, 47000)),
    ("pedro bidegain", ("San Lorenzo (Bajo Flores)", -34.6522, -58.4402, 47000)),
    ("duco", ("Huracán (Parque Patricios)", -34.6436, -58.3967, 48000)),
    ("cilindro", ("Racing (Avellaneda)", -34.6678, -58.3683, 51000)),
    ("presidente peron", ("Racing (Avellaneda)", -34.6678, -58.3683, 51000)),
    ("libertadores de america", ("Independiente (Avellaneda)", -34.6702, -58.3710, 42000)),
    ("ricardo bochini", ("Independiente (Avellaneda)", -34.6702, -58.3710, 42000)),
    ("diego armando maradona", ("Argentinos (La Paternal)", -34.6063, -58.4762, 26000)),
    ("ciudad de vicente lopez", ("Platense (Saavedra)", -34.5320, -58.4866, 28000)),
    ("platense", ("Platense (Saavedra)", -34.5320, -58.4866, 28000)),
    ("fortaleza", ("Lanús", -34.7139, -58.3940, 47000)),
    ("nestor diaz perez", ("Lanús", -34.7139, -58.3940, 47000)),
    ("florencio sola", ("Banfield", -34.7465, -58.3940, 34000)),
    ("jose dellagiovanna", ("Tigre (Victoria)", -34.4152, -58.5917, 26000)),
    ("norberto tomaghello", ("Defensa (Florencio Varela)", -34.8024, -58.2659, 20000)),
    ("claudio chiqui tapia", ("Barracas Central", -34.6430, -58.3890, 4500)),
    ("guillermo laza", ("Riestra (Bajo Flores)", -34.6630, -58.4420, 3000)),
    ("jorge luis hirschi", ("Estudiantes (La Plata)", -34.9149, -57.9461, 30000)),
    ("uno", ("Estudiantes (La Plata)", -34.9149, -57.9461, 30000)),
    ("juan carmelo zerillo", ("Gimnasia (La Plata)", -34.9130, -57.9610, 26000)),
    ("bosque", ("Gimnasia (La Plata)", -34.9130, -57.9610, 26000)),
]

# Salas y predios de recitales (nombre de Songkick sin tildes -> sitio)
SALAS = [
    ("movistar arena", ("Movistar Arena", -34.5925, -58.4475, 15000)),
    ("luna park", ("Luna Park", -34.6024, -58.3686, 8000)),
    ("monumental", ("River (Núñez)", -34.5453, -58.4498, 70000)),
    ("river plate", ("River (Núñez)", -34.5453, -58.4498, 70000)),
    ("velez", ("Vélez (Liniers)", -34.6355, -58.5206, 45000)),
    ("amalfitani", ("Vélez (Liniers)", -34.6355, -58.5206, 45000)),
    ("unico", ("Estadio Único (La Plata)", -34.9136, -57.9890, 50000)),
    ("obras", ("Estadio Obras", -34.5463, -58.4497, 4500)),
    ("hipodromo", ("Hipódromo de Palermo", -34.5680, -58.4290, 30000)),
    ("gran rex", ("Teatro Gran Rex", -34.6035, -58.3790, 3300)),
    ("opera", ("Teatro Ópera", -34.6036, -58.3795, 2500)),
    ("vorterix", ("Teatro Vorterix", -34.5810, -58.4500, 1500)),
    ("c art media", ("C Art Media", -34.5940, -58.4460, 2500)),
    ("complejo art media", ("C Art Media", -34.5940, -58.4460, 2500)),
    ("punta carrasco", ("Punta Carrasco", -34.5580, -58.4030, 3000)),
    ("tecnopolis", ("Tecnópolis", -34.5590, -58.5130, 20000)),
    ("campo argentino de polo", ("Campo de Polo", -34.5720, -58.4260, 30000)),
    ("groove", ("Groove", -34.5850, -58.4250, 1500)),
    ("costanera sur", ("Costanera Sur", -34.6130, -58.3570, 10000)),
    ("estadio ferro", ("Estadio Ferro", -34.6190, -58.4490, 20000)),
]
MIN_CAPACIDAD_EVENTO = 1500

# Cruceros: capacidad de pasajeros (doble ocupación) de los que suelen venir.
BUQUES = {
    "msc splendida": 3900, "msc seaview": 4100, "msc preziosa": 3500, "msc poesia": 2550,
    "msc fantasia": 3300, "costa diadema": 4950, "costa serena": 3780, "costa favolosa": 3000,
    "costa pacifica": 3000, "celebrity equinox": 2850, "celebrity infinity": 2170,
    "celebrity eclipse": 2850, "majestic princess": 3560, "sapphire princess": 2670,
    "island princess": 2000, "oosterdam": 1960, "zaandam": 1430, "volendam": 1430,
    "norwegian star": 2350, "norwegian sun": 1900, "viking jupiter": 930, "viking polaris": 380,
    "seabourn sojourn": 450, "silver dawn": 600, "azamara pursuit": 700, "oceania insignia": 680,
    "oceania riviera": 1250, "regal princess": 3560, "crown princess": 3080,
}
CRUCERO_OCUPACION = 0.75
CRUCERO_SIN_DATO = 2000      # buque grande que no está en la tabla
CRUCERO_CHICO = 250          # expedición (sin horario en el calendario)

# ------------------------------------------------------------------ utilidades


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def plain(s):
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9. ]", " ", s)).strip()


def fetch(url, accept="text/html,application/json"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept,
                                               "Accept-Language": "es-AR,es;q=0.9,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "replace")


def iso(dt):
    return dt.astimezone(TZ).isoformat(timespec="minutes")


def find_site(name, table):
    n = plain(name)
    for key, site in table:
        if re.search(r"\b" + re.escape(key) + r"\b", n):
            return site
    return None


def item(tipo, sitio, titulo, inicio, salida, gente, fuente, capacidad=None):
    nombre, lat, lon = sitio[0], sitio[1], sitio[2]
    d = {
        "lugar": "OTR", "tipo": tipo, "sitio": nombre, "lat": lat, "lon": lon,
        "titulo": titulo, "inicio": iso(inicio), "salida_gente": iso(salida),
        "pasajeros_est": int(min(MAX_PEOPLE, round(gente / 10) * 10)), "fuente": fuente,
    }
    if capacidad:
        d["capacidad"] = int(capacidad)
    return d


# ------------------------------------------------------------------ cruceros
MESES = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"])}


def parse_cruisemapper(page, now):
    """Filas de la tabla .portItemSchedule: Día | Buque | Llega | Sale."""
    out = []
    m = re.search(r'class="[^"]*portItemSchedule[^"]*"(.*?)</table>', page, re.S)
    if not m:
        return out
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 3:
            continue
        txt = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip() for c in cells]
        dm = re.search(r"(\d{1,2}) ([A-Za-z]+),? (\d{4})", txt[0])
        if not dm or dm.group(2).lower() not in MESES:
            continue
        day = datetime(int(dm.group(3)), MESES[dm.group(2).lower()], int(dm.group(1)), tzinfo=TZ)
        ship = txt[1]
        tm = re.search(r"(\d{1,2}):(\d{2})", txt[2])
        cap = BUQUES.get(plain(ship))
        if tm:
            llega = day.replace(hour=int(tm.group(1)), minute=int(tm.group(2)))
            gente = (cap or CRUCERO_SIN_DATO) * CRUCERO_OCUPACION
        else:
            # Sin horario suelen ser barcos de expedición; si es un buque conocido, llega ~7.
            llega = day.replace(hour=7 if cap else 8)
            gente = cap * CRUCERO_OCUPACION if cap else CRUCERO_CHICO
        # Bajan por tandas durante unas 3 horas: 3 puntos de un tercio cada uno.
        for k, mins in enumerate((60, 120, 180)):
            out.append(item("crucero", TERMINAL_CRUCEROS, ship + (" (bajan tanda %d de 3)" % (k + 1)),
                            llega, llega + timedelta(minutes=mins), gente / 3, "CruiseMapper",
                            capacidad=cap))
    return out


def cruceros(now):
    out = []
    months = {now.strftime("%Y-%m"), (now + timedelta(days=2)).strftime("%Y-%m")}
    for ym in sorted(months):
        page = fetch("https://www.cruisemapper.com/ports/buenos-aires-port-103?month=" + ym)
        out += parse_cruisemapper(page, now)
    return out


# ------------------------------------------------------------------ fútbol
LIGAS = ["arg.1", "arg.copa", "conmebol.libertadores", "conmebol.sudamericana"]
FUTBOL_SALIDA_MIN = 115     # 90 + entretiempo + descuento
FUTBOL_OCUPACION = 0.6      # cancha llena a medias, en promedio


def parse_espn(j):
    out = []
    for ev in j.get("events", []) or []:
        try:
            comp = (ev.get("competitions") or [{}])[0]
            venue = comp.get("venue") or {}
            vname = venue.get("fullName") or ""
            site = find_site(vname, ESTADIOS)
            if not site:
                continue
            inicio = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
            gente = site[3] * FUTBOL_OCUPACION
            nombre = re.sub(r" at ", " vs ", ev.get("name") or ev.get("shortName") or "Partido")
            out.append(item("futbol", site, nombre,
                            inicio, inicio + timedelta(minutes=FUTBOL_SALIDA_MIN), gente, "ESPN",
                            capacidad=site[3]))
        except Exception as e:  # un partido raro no frena el resto
            log("espn: evento salteado:", e)
    return out


def futbol(now):
    out, errs = [], 0
    for d in (now, now + timedelta(days=1)):
        for liga in LIGAS:
            url = ("https://site.api.espn.com/apis/site/v2/sports/soccer/%s/scoreboard?dates=%s"
                   % (liga, d.strftime("%Y%m%d")))
            try:
                out += parse_espn(json.loads(fetch(url, "application/json")))
            except Exception as e:
                errs += 1
                log("espn", liga, "falló:", e)
    if errs == 2 * len(LIGAS):
        raise RuntimeError("ESPN no respondió")
    return out


# ------------------------------------------------------------------ recitales y eventos
EVENTO_SALIDA_MIN = 150     # un recital dura ~2,5 h desde la hora anunciada
EVENTO_OCUPACION = 0.8
EVENTO_HORA_DEFAULT = 21


def parse_songkick(page):
    out = []
    for raw in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(html.unescape(raw.strip()))
        except Exception:
            continue
        for ev in data if isinstance(data, list) else [data]:
            if not isinstance(ev, dict) or "Event" not in str(ev.get("@type", "")):
                continue
            loc = ev.get("location") or {}
            if isinstance(loc, list):
                loc = loc[0] if loc else {}
            site = find_site(loc.get("name", ""), SALAS)
            if not site or site[3] < MIN_CAPACIDAD_EVENTO:
                continue
            sd = str(ev.get("startDate") or "")
            try:
                if "T" in sd:
                    inicio = datetime.fromisoformat(sd)
                    inicio = inicio.replace(tzinfo=TZ) if inicio.tzinfo is None else inicio
                else:
                    inicio = datetime.fromisoformat(sd[:10]).replace(hour=EVENTO_HORA_DEFAULT, tzinfo=TZ)
            except ValueError:
                continue
            name = re.sub(r"\s*@.*$", "", html.unescape(str(ev.get("name") or "Evento"))).strip()
            out.append(item("evento", site, name, inicio, inicio + timedelta(minutes=EVENTO_SALIDA_MIN),
                            site[3] * EVENTO_OCUPACION, "Songkick", capacidad=site[3]))
    return out


def eventos(now):
    out = []
    for p in (1, 2, 3):
        url = "https://www.songkick.com/es/metro-areas/32911-argentina-buenos-aires"
        page = fetch(url + ("?page=%d" % p if p > 1 else ""))
        got = parse_songkick(page)
        out += got
        if "ld+json" not in page:
            break
    # Songkick repite el mismo show en varias fechas/páginas: sacar duplicados.
    seen, uniq = set(), []
    for it in out:
        k = (it["sitio"], it["inicio"])
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    return uniq


# ------------------------------------------------------------------ armado
FUENTES = [("crucero", cruceros), ("futbol", futbol), ("evento", eventos)]


def load_prev():
    if os.environ.get("NO_CACHE") == "1":
        return {}
    try:
        return json.loads(fetch(PREV_URL + "?t=%d" % datetime.now().timestamp(), "application/json"))
    except Exception as e:
        log("sin otros.json anterior:", e)
        return {}


def main():
    now = datetime.now(TZ)
    prev = load_prev()
    prev_items = prev.get("items") or []
    prev_src = prev.get("fuentes") or {}
    items, fuentes = [], {}
    for tipo, fn in FUENTES:
        last = prev_src.get(tipo)
        fresh = False
        if last:
            try:
                fresh = now - datetime.fromisoformat(last) < timedelta(hours=REFRESH_H[tipo])
            except ValueError:
                pass
        if fresh:
            got = [i for i in prev_items if i.get("tipo") == tipo]
            fuentes[tipo] = last
            log(tipo, ": reuso", len(got), "de la corrida anterior")
        else:
            try:
                got = fn(now)
                fuentes[tipo] = iso(now)
                log(tipo, ": ", len(got), "consultados")
            except Exception as e:
                # Si la fuente falla, mantener lo anterior (y reintentar en la próxima corrida).
                got = [i for i in prev_items if i.get("tipo") == tipo]
                if last:
                    fuentes[tipo] = last
                log(tipo, ": falló (", e, "), reuso", len(got))
        items += got

    lo, hi = now - timedelta(minutes=KEEP_BEFORE_MIN), now + timedelta(hours=KEEP_AHEAD_H)
    items = [i for i in items if lo <= datetime.fromisoformat(i["salida_gente"]) <= hi]
    items.sort(key=lambda i: i["salida_gente"])
    out = {"generado_en": iso(now), "fuentes": fuentes, "items": items}
    path = os.environ.get("OTROS_FILE", "public/otros.json")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    log("otros.json:", len(items), "items")


if __name__ == "__main__":
    main()
