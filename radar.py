#!/usr/bin/env python3
"""Radar de arribos: avisa por ntfy cuando aterrizan vuelos en EZE/AEP
y cuando están por llegar barcos de Buquebus y Colonia Express.

Corre en GitHub Actions cada ~10 minutos. Solo usa la biblioteca estándar.
Variables de entorno:
  NTFY_TOPIC   tema de ntfy (obligatorio salvo DRY_RUN=1)
  NTFY_SERVER  servidor ntfy (por defecto https://ntfy.sh)
  STATE_FILE   archivo de estado (por defecto state/state.json)
  DRY_RUN=1    imprime los avisos en vez de mandarlos
  TEST_NTFY=1  manda un aviso de prueba y termina
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Argentina/Buenos_Aires")

# ---------------------------------------------------------------- ajustes
AIRPORTS = ["EZE", "AEP"]
# Aviso anticipado: avisar cada vuelo cuando le faltan esta cantidad de minutos para aterrizar.
FLIGHT_LEAD_MIN = 60
# Además avisar cuando aterriza (confirmación). Apagado por defecto.
ALERT_ON_LANDED = False
# Avisar solo aterrizajes de hace menos de esto (evita avisos viejos tras un corte).
FLIGHT_MAX_AGE_MIN = 40
# Minutos desde que toca tierra hasta que sale la gente (estimado).
EXIT_MIN_INTERNACIONAL = 45
EXIT_MIN_CABOTAJE = 20
# Avisar barcos que llegan dentro de estos minutos.
BOAT_LEAD_MIN = 45
# Minutos desde que amarra hasta que sale la gente (estimado, según el PRD 20-30).
BOAT_EXIT_MIN = 25
# Fallas seguidas de una fuente antes de avisar el error.
ERROR_THRESHOLD = 3

AA2000_URL = (
    "https://webaa-api-h4d5amdfcze7hthn.a02.azurefd.net/web-prod/v1/api-aa/"
    "all-flights?c=500&idarpt={arpt}&movtp=A&f={fecha}"
)
BUQUEBUS_URL = (
    "https://www.buquebus.com/api/bqb/arrivals-and-departures/"
    "get-by-port-and-date?port=BUE&date={fecha}"
)
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

TERMINAL_BUQUEBUS = "Dársena Norte (Antártida Argentina 821)"
TERMINAL_CEXPRESS = "Dársena Sur (Pedro de Mendoza 330)"

# ------------------------------------------------- Colonia Express (fijo)
# Fuente: coloniaexpress.com > Horarios y rutas, vigente 01/12/2026 al 31/05/2027.
# Solo importan las salidas que llegan a Buenos Aires. Los de Montevideo y
# Punta del Este viajan en bus hasta Colonia y llegan en estos mismos barcos.
CE_COLONIA_MIN = 75   # Colonia -> Buenos Aires: 1 h 15 min
CE_CARMELO_MIN = 150  # Carmelo -> Buenos Aires: 2 h 30 min (jueves a lunes)

CE_A = ["08:30", "10:00", "16:15", "18:00", "20:15"]
CE_B = ["09:30", "16:00", "18:00", "20:15"]
CE_C = ["08:30", "10:00", "16:15"]  # 24/12 y 31/12, sin Carmelo
CE_D = ["10:00", "12:55", "15:30", "18:00", "19:30", "22:00", "23:30"]
CE_E = ["08:30", "10:30", "16:15", "18:00", "20:15"]
CE_F = ["10:00", "12:55", "15:00", "18:00", "20:00", "22:00", "23:45"]
CE_ABR_MAY = ["08:30", "10:30", "16:30", "18:00", "20:30"]


def _rng(a, b):
    d, out = a, []
    while d <= b:
        out.append(d)
        d += timedelta(days=1)
    return out


def _dates(*specs):
    out = set()
    for s in specs:
        if isinstance(s, tuple):
            out.update(_rng(*s))
        else:
            out.add(s)
    return out


D = date
CE_OVERRIDES = [
    (_dates((D(2026, 12, 21), D(2026, 12, 23)), (D(2026, 12, 26), D(2026, 12, 30)),
            (D(2027, 1, 8), D(2027, 1, 9)), (D(2027, 1, 14), D(2027, 1, 15)),
            (D(2027, 1, 28), D(2027, 1, 30)), (D(2027, 2, 4), D(2027, 2, 5))), CE_B, True),
    (_dates(D(2026, 12, 24), D(2026, 12, 31)), CE_C, False),
    (_dates((D(2027, 1, 2), D(2027, 1, 4)), (D(2027, 1, 16), D(2027, 1, 17)),
            (D(2027, 1, 31), D(2027, 2, 2)), (D(2027, 2, 8), D(2027, 2, 9))), CE_D, True),
    (_dates((D(2027, 3, 2), D(2027, 3, 12)), (D(2027, 3, 16), D(2027, 3, 26)),
            (D(2027, 3, 30), D(2027, 3, 31))), CE_E, True),
    (_dates(D(2027, 3, 28)), CE_F, True),
]
CE_VALID_FROM = D(2026, 12, 1)
CE_VALID_TO = D(2027, 5, 31)


def ce_schedule(day):
    """Devuelve (salidas de Colonia, hay Carmelo) para ese día, o None si no hay datos."""
    if day < CE_VALID_FROM or day > CE_VALID_TO:
        return None
    if day >= D(2027, 4, 1):
        return CE_ABR_MAY, True
    for dates, sched, carmelo in CE_OVERRIDES:
        if day in dates:
            return sched, carmelo
    return CE_A, True


def ce_arrivals(day):
    """Arribos a Buenos Aires de barcos que SALEN ese día."""
    sched = ce_schedule(day)
    if sched is None:
        return None
    salidas, carmelo = sched
    out = []
    for hhmm in salidas:
        dep = datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time(), TZ)
        out.append(("Colonia", hhmm, dep + timedelta(minutes=CE_COLONIA_MIN)))
    # Carmelo: jueves (3) a lunes (0)
    if carmelo and day.weekday() in (3, 4, 5, 6, 0):
        dep = datetime.combine(day, datetime.strptime("17:30", "%H:%M").time(), TZ)
        out.append(("Carmelo", "17:30", dep + timedelta(minutes=CE_CARMELO_MIN)))
    return out


# Datos crudos de la corrida, para arribos.json (la vista web).
DATOS = {"vuelos": {}, "buquebus": [], "cexpress": []}
JSON_VENTANA_ATRAS_MIN = 60
JSON_VENTANA_ADELANTE_MIN = 240
PAX_EST = {"WB": 220, "NB": 120, "BQB": 300, "CEX": 200}  # estimados [suposición]

# ------------------------------------------------------------ utilidades
def log(*a):
    print(*a, file=sys.stderr, flush=True)


def fetch_json(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "es-AR,es;q=0.9",
                "Origin": "https://www.aeropuertosargentina.com" if "azurefd" in url else "https://www.buquebus.com",
                "Referer": "https://www.aeropuertosargentina.com/" if "azurefd" in url else "https://www.buquebus.com/info/arribos-y-partidas",
            })
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            last = e
            log(f"  intento {i + 1} falló: {url} -> {e}")
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def parse_aa(s, now):
    """'20/12 16:46' -> datetime con el año más cercano a now."""
    if not s:
        return None
    try:
        dm, hm = s.strip().split(" ")
        d, m = (int(x) for x in dm.split("/"))
        h, mi = (int(x) for x in hm.split(":"))
    except ValueError:
        return None
    best = None
    for y in (now.year - 1, now.year, now.year + 1):
        try:
            dt = datetime(y, m, d, h, mi, tzinfo=TZ)
        except ValueError:
            continue
        if best is None or abs(dt - now) < abs(best - now):
            best = dt
    return best


def hm(dt):
    return dt.strftime("%H:%M")


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        st = {}
    st.setdefault("flights", {})
    st.setdefault("boats", {})
    st.setdefault("errors", {})
    st.setdefault("error_alerted", {})
    st.setdefault("flags", {})
    return st


def save_state(path, st, now):
    # Limpiar lo de hace más de 3 días.
    cutoff = (now - timedelta(days=3)).timestamp()
    for k in ("flights", "boats"):
        st[k] = {i: t for i, t in st[k].items() if t >= cutoff}
    st["last_run"] = now.isoformat()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


class Notifier:
    def __init__(self):
        self.topic = os.environ.get("NTFY_TOPIC", "").strip()
        self.server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
        self.dry = os.environ.get("DRY_RUN") == "1"
        self.sent = 0
        if not self.topic and not self.dry:
            raise SystemExit("Falta NTFY_TOPIC (cargalo como secreto del repo).")

    def send(self, title, message, priority=3, tags=None):
        self.sent += 1
        if self.dry:
            print(f"\n[{priority}] {title}\n{message}\n")
            return
        body = json.dumps({
            "topic": self.topic, "title": title, "message": message,
            "priority": priority, "tags": tags or [],
        }).encode("utf-8")
        req = urllib.request.Request(self.server, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()


def source_ok(st, ntfy, src, nombre):
    if st["error_alerted"].get(src):
        ntfy.send(f"Volvieron los datos de {nombre}", "La fuente responde de nuevo.", 2, ["white_check_mark"])
    st["errors"][src] = 0
    st["error_alerted"][src] = False


def source_fail(st, ntfy, src, nombre, err):
    n = st["errors"].get(src, 0) + 1
    st["errors"][src] = n
    log(f"ERROR {src} ({n} seguidas): {err}")
    if n >= ERROR_THRESHOLD and not st["error_alerted"].get(src):
        ntfy.send(f"Sin datos de {nombre}",
                  f"Fallaron {n} consultas seguidas. Mientras tanto no vas a recibir avisos de {nombre}.\n{str(err)[:200]}",
                  3, ["warning"])
        st["error_alerted"][src] = True


# ------------------------------------------------------------------ vuelos
def check_flights(now, st, ntfy):
    fechas = [now.date()]
    if now.hour < 4:  # vuelos de ayer que aterrizan pasada la medianoche
        fechas.insert(0, now.date() - timedelta(days=1))
    nuevos, proximos = [], []
    for arpt in AIRPORTS:
        try:
            vistos = {}
            for f in fechas:
                data = fetch_json(AA2000_URL.format(arpt=arpt, fecha=f.strftime("%d-%m-%Y")))
                if not isinstance(data, list):
                    raise RuntimeError(f"respuesta inesperada: {str(data)[:120]}")
                for v in data:
                    vistos[v.get("id")] = v
            DATOS["vuelos"][arpt] = list(vistos.values())
            source_ok(st, ntfy, f"aa2000_{arpt}", arpt)
        except Exception as e:  # noqa: BLE001
            source_fail(st, ntfy, f"aa2000_{arpt}", arpt, e)
            continue

        for v in vistos.values():
            estado = (v.get("estes") or "").strip()
            if estado.lower().startswith(("cancel", "desvi")):
                continue
            aterrizo = parse_aa(v.get("atda"), now) if estado.lower().startswith("aterriz") else None
            eta = aterrizo or parse_aa(v.get("etda"), now) or parse_aa(v.get("stda"), now)
            if eta is None:
                continue
            intl = v.get("id_flight_reg") == "I" or v.get("sector") == "INT"
            base = parse_aa(v.get("blockon"), now) or eta
            try:
                pax = int(v.get("pasajeros") or 0)
            except ValueError:
                pax = 0
            info = {
                "arpt": arpt, "nro": (v.get("nro") or "").strip(),
                "origen": (v.get("destorig") or "").strip(), "estado": estado,
                "eta": eta, "salida": base + timedelta(minutes=EXIT_MIN_INTERNACIONAL if intl else EXIT_MIN_CABOTAJE),
                "pax": pax, "intl": intl, "term": (v.get("termsec") or "").strip(),
                "wb": v.get("acft_body") == "WB",
            }
            # Aviso anticipado
            pre = f"pre:{arpt}:{v.get('id')}"
            if pre not in st["flights"] and aterrizo is None:
                faltan = (eta - now).total_seconds() / 60
                if 0 <= faltan <= FLIGHT_LEAD_MIN:
                    st["flights"][pre] = now.timestamp()
                    proximos.append(info)
            # Aviso de aterrizaje (opcional)
            fid = f"{arpt}:{v.get('id')}"
            if aterrizo is not None and fid not in st["flights"]:
                st["flights"][fid] = now.timestamp()
                edad = (now - aterrizo).total_seconds() / 60
                if ALERT_ON_LANDED and -5 <= edad <= FLIGHT_MAX_AGE_MIN:
                    nuevos.append(info)

    if proximos:
        proximos.sort(key=lambda x: x["eta"])
        _send_flights(ntfy, proximos, f"Llegan en la próxima hora: {len(proximos)}", "~", True)
    if nuevos:
        nuevos.sort(key=lambda x: (-x["pax"], x["eta"]))
        _send_flights(ntfy, nuevos, f"Aterrizaron {len(nuevos)}", "", False)


def _send_flights(ntfy, lista, titulo, marca_hora, mostrar_estado):
    por = {a: sum(1 for n in lista if n["arpt"] == a) for a in AIRPORTS}
    total_pax = sum(n["pax"] for n in lista)
    titulo += " · " + " · ".join(f"{a} {c}" for a, c in por.items() if c)
    if total_pax:
        titulo += f" · ~{total_pax} pax"
    lineas = []
    for n in lista:
        extra = f" · {n['pax']} pax" if n["pax"] else ""
        term = f" Term {n['term']}" if n["arpt"] == "EZE" and n["term"] else ""
        est = f" ({n['estado']})" if mostrar_estado and n["estado"].lower().startswith("demor") else ""
        lineas.append(f"{n['arpt']}{term} {marca_hora}{hm(n['eta'])} {n['nro']} {n['origen']}{extra} · salen ~{hm(n['salida'])}{est}")
    ntfy.send(titulo, "\n".join(lineas), 3, ["airplane"])


# ------------------------------------------------------------------ barcos
def boat_alert(now, st, ntfy, key, empresa, origen, llega, terminal):
    if key in st["boats"]:
        return
    faltan = (llega - now).total_seconds() / 60
    if faltan > BOAT_LEAD_MIN:
        return
    st["boats"][key] = now.timestamp()
    if faltan < -10:
        return  # ya llegó hace rato
    gente = llega + timedelta(minutes=BOAT_EXIT_MIN)
    cuando = f"en {int(faltan)} min" if faltan > 0 else "ya amarrando"
    ntfy.send(f"{empresa} llega {hm(llega)} ({cuando})",
              f"Desde {origen} · {terminal}\nGente afuera ~{hm(gente)}", 3, ["ship"])


def check_buquebus(now, st, ntfy):
    fechas = [now.date()]
    if now.hour < 3:
        fechas.insert(0, now.date() - timedelta(days=1))
    try:
        arribos = []
        for f in fechas:
            data = fetch_json(BUQUEBUS_URL.format(fecha=f.isoformat()))
            if not isinstance(data, dict) or "data" not in data:
                raise RuntimeError(f"respuesta inesperada: {str(data)[:120]}")
            arribos += data["data"].get("arrivals") or []
        DATOS["buquebus"] = arribos
        source_ok(st, ntfy, "buquebus", "Buquebus")
    except Exception as e:  # noqa: BLE001
        source_fail(st, ntfy, "buquebus", "Buquebus", e)
        return
    origenes = {"COL": "Colonia", "MVD": "Montevideo", "PDP": "Punta del Este"}
    for a in arribos:
        if a.get("arrivalPort") != "BUE":
            continue
        try:
            llega = datetime.strptime(a["arrivalDate"], "%d/%m/%Y %H:%M").replace(tzinfo=TZ)
        except (KeyError, ValueError):
            continue
        key = f"BQB:{a.get('sailingCode')}:{a['arrivalDate']}"
        origen = origenes.get(a.get("departurePort"), a.get("departurePort", "?"))
        boat_alert(now, st, ntfy, key, "Buquebus", origen, llega, TERMINAL_BUQUEBUS)


def check_colonia_express(now, st, ntfy):
    hoy = now.date()
    lista = ce_arrivals(hoy)
    if lista is None:
        if not st["flags"].get("ce_vencido"):
            ntfy.send("Horarios de Colonia Express vencidos",
                      "Hay que cargar los horarios nuevos en radar.py. Pedíselo a Claude.", 3, ["warning"])
            st["flags"]["ce_vencido"] = True
        return
    ayer = ce_arrivals(hoy - timedelta(days=1)) or []
    DATOS["cexpress"] = ayer + lista + (ce_arrivals(hoy + timedelta(days=1)) or [])
    for origen, sale, llega in ayer + lista:
        key = f"CE:{llega.isoformat()}:{origen}"
        boat_alert(now, st, ntfy, key, "Colonia Express", f"{origen} (sale {sale})", llega, TERMINAL_CEXPRESS)


# ------------------------------------------------------------ arribos.json
def iso(dt):
    return dt.isoformat(timespec="minutes") if dt else None


def build_json(now):
    desde = now - timedelta(minutes=JSON_VENTANA_ATRAS_MIN)
    hasta = now + timedelta(minutes=JSON_VENTANA_ADELANTE_MIN)
    items = []
    for arpt, vuelos in DATOS["vuelos"].items():
        for v in vuelos:
            prog = parse_aa(v.get("stda"), now)
            real = parse_aa(v.get("atda"), now)
            est = real or parse_aa(v.get("etda"), now) or prog
            if est is None or not (desde <= est <= hasta):
                continue
            intl = v.get("id_flight_reg") == "I" or v.get("sector") == "INT"
            base = parse_aa(v.get("blockon"), now) or est
            try:
                pax = int(v.get("pasajeros") or 0) or None
            except ValueError:
                pax = None
            cuerpo = v.get("acft_body") if v.get("acft_body") in ("WB", "NB") else None
            items.append({
                "lugar": arpt, "vuelo": (v.get("nro") or "").strip(),
                "origen": (v.get("destorig") or "").strip(),
                "hora_programada": iso(prog), "hora_estimada": iso(est),
                "salida_gente": iso(base + timedelta(minutes=EXIT_MIN_INTERNACIONAL if intl else EXIT_MIN_CABOTAJE)),
                "estado": (v.get("estes") or "").strip(), "tipo": "I" if intl else "D",
                "cuerpo": cuerpo, "pasajeros": pax,
                "pasajeros_est": pax or PAX_EST.get(cuerpo or "NB"),
                "terminal": (v.get("termsec") or "").strip() or None,
            })
    origenes = {"COL": "Colonia", "MVD": "Montevideo", "PDP": "Punta del Este"}
    vistos = set()
    for a in DATOS["buquebus"]:
        if a.get("arrivalPort") != "BUE":
            continue
        try:
            llega = datetime.strptime(a["arrivalDate"], "%d/%m/%Y %H:%M").replace(tzinfo=TZ)
        except (KeyError, ValueError):
            continue
        k = (a.get("sailingCode"), a["arrivalDate"])
        if k in vistos or not (desde <= llega <= hasta):
            continue
        vistos.add(k)
        items.append(_barco("BQB", origenes.get(a.get("departurePort"), a.get("departurePort")), llega, now))
    for origen, _sale, llega in DATOS["cexpress"]:
        if desde <= llega <= hasta:
            items.append(_barco("CEX", origen, llega, now))
    items.sort(key=lambda x: x["hora_estimada"])
    return {"generado_en": iso(now), "items": items}


def _barco(lugar, origen, llega, now):
    return {
        "lugar": lugar, "vuelo": None, "origen": origen,
        "hora_programada": iso(llega), "hora_estimada": iso(llega),
        "salida_gente": iso(llega + timedelta(minutes=BOAT_EXIT_MIN)),
        "estado": "Arribado" if llega <= now else "Programado", "tipo": "barco",
        "cuerpo": None, "pasajeros": None, "pasajeros_est": PAX_EST[lugar], "terminal": None,
    }


# -------------------------------------------------------------------- main
def main():
    ntfy = Notifier()
    now = datetime.now(TZ)
    if os.environ.get("NOW"):  # para pruebas: NOW=2026-12-20T18:10
        now = datetime.fromisoformat(os.environ["NOW"]).replace(tzinfo=TZ)
    if os.environ.get("TEST_NTFY") == "1":
        ntfy.send("Radar de arribos: prueba",
                  f"Si ves esto con el celular bloqueado, anda. {hm(now)}", 3, ["satellite"])
        return
    path = os.environ.get("STATE_FILE", "state/state.json")
    st = load_state(path)
    log(f"Corrida {now.isoformat()} (última: {st.get('last_run')})")
    for fn in (check_flights, check_buquebus, check_colonia_express):
        try:
            fn(now, st, ntfy)
        except Exception as e:  # noqa: BLE001  un bug en una fuente no frena a las otras
            log(f"ERROR inesperado en {fn.__name__}: {e!r}")
    save_state(path, st, now)
    out = os.environ.get("JSON_FILE", "public/arribos.json")
    try:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(build_json(now), f, ensure_ascii=False, indent=1)
    except Exception as e:  # noqa: BLE001
        log(f"ERROR escribiendo {out}: {e!r}")
    log(f"Avisos enviados: {ntfy.sent}")


if __name__ == "__main__":
    main()
