#!/usr/bin/env python3
"""Aggiorna position.js con l'ultima posizione AIS gratuita della Laura Bassi.

Legge la pagina pubblica di ShipInfo, prende coordinate, orario, velocita e
rotta dell'ultima osservazione gratuita e, se e' piu recente di quella gia
pubblicata, riscrive solo la riga "ship", aggiunge la vecchia posizione in
fondo a "track" e aggiorna "area" e "where".

Uso:
  python3 scripts/update_position.py               # legge ShipInfo
  python3 scripts/update_position.py --html f.html # legge un file (per prove)
  python3 scripts/update_position.py --dry-run     # non scrive niente

Esce con 0 anche quando non c'e niente di nuovo. Esce con 1 quando la pagina
non si legge o i dati non tornano: in quel caso non scrive niente.
"""
import argparse
import datetime as dt
import html.parser
import json
import math
import os
import re
import sys
import time
import urllib.request

URL = "https://www.shipinfo.net/find_vessel_LAURA%20BASSI_IMO-9114256_MMSI-247405400"
UA = "AnnaFinder/1.0 (+https://scozzns-maker.github.io/annafinder/)"
POSITION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "position.js")
MIN_NEW_HOURS = 1.0     # una posizione deve essere piu nuova di almeno 1 ora
MAX_KNOTS = 30.0        # oltre questa velocita media il dato non e' credibile
TRACK_MIN_KM = 20.0     # punti di track piu vicini di cosi non si aggiungono
R_KM = 6371.0088


class TextOnly(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        elif tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "dt", "dd", "section"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        else:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def page_text(raw):
    p = TextOnly()
    p.feed(raw)
    return re.sub(r"\s+", " ", "".join(p.parts)).strip()


def fetch(url, tries=3):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html", "Accept-Language": "en"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            print(f"ShipInfo non risponde ({e}), riprovo tra 30 secondi.")
            time.sleep(30)


TS = r"(\d{1,2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}) UTC"


def parse(text):
    m = re.search(r"Coordinates\s*:?\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)", text)
    if not m:
        raise ValueError("nessuna coordinata trovata nella pagina")
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"coordinate fuori scala: {lat}, {lon}")

    # Sezione della posizione gratuita: dall'intestazione fino alle coordinate.
    anchors = [text.find(a) for a in ("Free AIS position", "Latest accessible AIS observation",
                                      "Latest free AIS", "accessible AIS observation")]
    anchors = [a for a in anchors if 0 <= a < m.start()]
    start = min(anchors) if anchors else max(0, m.start() - 1500)
    section = text[start:m.end() + 50]

    t = re.search(r"Position time\s*:?\s*" + TS, text) or re.search(TS, section)
    if not t:
        raise ValueError("nessun orario della posizione trovato")
    fix = dt.datetime.strptime(t.group(1), "%d %b %Y %H:%M").replace(tzinfo=dt.timezone.utc)

    sp = re.search(r"Speed\s*:?\s*(\d+(?:\.\d+)?)\s*kn", section) or re.search(r"Speed\s*:?\s*(\d+(?:\.\d+)?)\s*kn", text)
    co = re.search(r"Course\s*:?\s*(\d+(?:\.\d+)?)\s*°", section) or re.search(r"Course\s*:?\s*(\d+(?:\.\d+)?)\s*°", text)
    speed = float(sp.group(1)) if sp else 0.0
    course = round(float(co.group(1))) % 360 if co else 0
    if speed > MAX_KNOTS:
        raise ValueError(f"velocita non credibile: {speed} kn")
    return {"lon": lon, "lat": lat, "fix": fix, "speed": speed, "course": course}


def gc_km(a, b):
    (lo1, la1), (lo2, la2) = [(math.radians(x), math.radians(y)) for x, y in (a, b)]
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * R_KM * math.asin(min(1, math.sqrt(h)))


PORTS = [("porto di Lyttelton", 172.72, -43.61), ("porto di Colón", -79.90, 9.36),
         ("porto di Balboa", -79.57, 8.95), ("porto di Napoli", 14.27, 40.84),
         ("porto di Trieste", 13.77, 45.65)]


def area_for(lon, lat):
    for name, plon, plat in PORTS:
        if gc_km((lon, lat), (plon, plat)) < 15:
            return name
    if lat < -70 and (lon >= 160 or lon <= -150):
        return "Mare di Ross"
    if lat < -50:
        return "Oceano Australe"
    if -6 <= lon <= 36 and 30 <= lat <= 46:
        return "Mar Mediterraneo"
    if -90 <= lon <= -59 and 9.4 <= lat <= 23:
        return "Mar dei Caraibi"
    if -70 < lon < 20:
        return "Oceano Atlantico"
    if 20 <= lon < 120:
        return "Oceano Indiano"
    return "Oceano Pacifico"


def where_for(area):
    if area.startswith("Oceano "):
        return "nell'" + area
    return "nel " + area


def fmt_fix(d):
    return d.strftime("%Y-%m-%dT%H:%M:00Z")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--html")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--file", default=POSITION_FILE)
    args = ap.parse_args()

    src = open(args.file, encoding="utf-8").read()
    body = src[src.index("window.ANNA = ") + len("window.ANNA = "):src.rindex(";")]
    cur = json.loads(body)
    old = cur["ship"]
    old_fix = dt.datetime.strptime(old["fix"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)

    raw = open(args.html, encoding="utf-8").read() if args.html else fetch(URL)
    new = parse(page_text(raw))
    now = dt.datetime.now(dt.timezone.utc)

    print(f"ShipInfo: {fmt_fix(new['fix'])}  {new['lat']:.5f}, {new['lon']:.5f}  {new['speed']} kn  {new['course']}°")
    print(f"Pagina:   {old['fix']}  {old['lat']:.5f}, {old['lon']:.5f}")

    hours = (new["fix"] - old_fix).total_seconds() / 3600
    if hours < MIN_NEW_HOURS:
        print("Nessuna posizione nuova.")
        return 0
    if new["fix"] > now + dt.timedelta(hours=2):
        raise ValueError("orario della posizione nel futuro")
    km = gc_km((old["lon"], old["lat"]), (new["lon"], new["lat"]))
    knots = km / 1.852 / hours
    if knots > MAX_KNOTS:
        raise ValueError(f"salto non credibile: {km:.0f} km in {hours:.1f} ore ({knots:.1f} nodi di media)")

    out = src
    ship_line = ('"ship": {{ "lon": {:.5f}, "lat": {:.5f}, "fix": "{}", "speed": {}, "course": {} }},'
                 .format(new["lon"], new["lat"], fmt_fix(new["fix"]), round(new["speed"], 1), new["course"]))
    out, n = re.subn(r'"ship": \{[^}]*\},', lambda _: ship_line, out, count=1)
    if n != 1:
        raise ValueError("riga ship non trovata in position.js")

    last = cur["track"][-1] if cur["track"] else None
    if not last or gc_km((last[0], last[1]), (old["lon"], old["lat"])) >= TRACK_MIN_KM:
        point = '[{:.5f}, {:.5f}, "{}"]'.format(old["lon"], old["lat"], old["fix"])
        out, n = re.subn(r'(\n    \[[^\n]*\])\n  \],', lambda m: m.group(1) + ",\n    " + point + "\n  ],", out, count=1)
        if n != 1:
            raise ValueError("fine di track non trovata in position.js")

    area = area_for(new["lon"], new["lat"])
    out = re.sub(r'"area": "[^"]*"', lambda _: '"area": ' + json.dumps(area, ensure_ascii=False), out, count=1)
    out = re.sub(r'"where": "[^"]*"', lambda _: '"where": ' + json.dumps(where_for(area), ensure_ascii=False), out, count=1)
    out = re.sub(r'"sources": "[^"]*"', '"sources": "ShipInfo"', out, count=1)

    check = json.loads(out[out.index("window.ANNA = ") + len("window.ANNA = "):out.rindex(";")])
    assert check["ship"]["fix"] == fmt_fix(new["fix"])

    msg = "Aggiorna la posizione della Laura Bassi ({} UTC)".format(new["fix"].strftime("%Y-%m-%d %H:%M"))
    print(f"Nuova posizione: {area}, {km:.0f} km dalla precedente in {hours:.1f} ore.")
    if args.dry_run:
        print(out)
        return 0
    open(args.file, "w", encoding="utf-8").write(out)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write("changed=true\n")
            f.write(f"message={msg}\n")
    print(msg)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f"ERRORE: {e}", file=sys.stderr)
        sys.exit(1)
