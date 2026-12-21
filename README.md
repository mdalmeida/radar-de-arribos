# Radar de arribos

Avisa al iPhone (con la app **ntfy**) cuando:

- aterriza un vuelo en **Ezeiza** o **Aeroparque** (un aviso por corrida con todos los aterrizajes nuevos, ordenados por pasajeros, con la hora estimada de salida de la gente);
- falta menos de 45 minutos para que llegue un barco de **Buquebus** o **Colonia Express** a Buenos Aires;
- va a empezar a **llover** en la Ciudad en menos de una hora (y si coincide con la salida de un recital o partido, lo dice);
- sale en las noticias un **paro** de colectivos, trenes o subte (con link a la nota);
- sale en las noticias un **corte de calles** programado en la Ciudad (marcha, obra, evento), con link;
- hay un **corte o demora en el subte** (solo con la clave de la API de Transporte de la Ciudad).

Estas alertas (`alertas.py`) también se ven arriba de todo en la página.

Corre gratis en GitHub Actions cada 10 minutos. Si una fuente falla 3 veces seguidas, avisa; y avisa cuando vuelve.

## Fuentes

| Fuente | De dónde sale |
|---|---|
| EZE / AEP | API interna de aeropuertosargentina.com (`all-flights`) |
| Buquebus | API interna de buquebus.com (`arrivals-and-departures`) |
| Lluvia | Open-Meteo, pronóstico cada 15 min (sin clave) |
| Paros | Titulares de Google News filtrados por palabras (no hay fuente oficial) |
| Cortes de calles | Titulares de Google News filtrados (marchas, obras, eventos en la Ciudad) |
| Subte | API de Transporte GCBA, `subtes/serviceAlerts` (clave gratis) |
| Colonia Express | Horarios fijos cargados en `radar.py`, vigentes del 01/12/2026 al 31/05/2027 |

Ninguna de las dos APIs es pública: si cambian, el radar avisa "Sin datos de ..." y hay que ajustar el script.

## Ajustes

Al principio de `radar.py`: minutos hasta que sale la gente (internacional 45, cabotaje 20, barcos 25), anticipación de los barcos (45 min) y aeropuertos.

## Configuración

- Secreto del repo `NTFY_TOPIC`: el nombre del canal de ntfy al que está suscripto el iPhone.
- Secretos opcionales `SUBTE_CLIENT_ID` y `SUBTE_CLIENT_SECRET`: credenciales gratis de la API de Transporte de la Ciudad. Sin ellos no hay avisos del subte.
- El repo tiene que ser **público** para que los minutos de Actions sean gratis e ilimitados.
- Prueba manual: Actions → Radar de arribos → Run workflow → tildar "Mandar solo un aviso de prueba".
