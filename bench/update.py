#!/usr/bin/env python3
"""Mise a jour quotidienne des placements de comparaison du site Axe Performance.

Ecrit bench.json a la racine du depot. Le site le lit pour afficher, sur les
memes dates que le compte Axe Performance, la variation de quelques placements
connus depuis le 25 juin 2026.

Regles de securite : si une source ne repond pas ou renvoie une valeur
incoherente, le fichier existant n'est PAS modifie (mieux vaut un chiffre date
qu'un chiffre faux).
"""
import datetime
import json
import os
import sys
import urllib.request

START = "2026-06-25"          # premier jour du suivi Axe Performance
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bench.json")
UA = "AxePerformance-bench/1.0 (+https://axeperformance.org)"

FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={id}&cosd={since}"
EURONEXT = ("https://live.euronext.com/en/ajax/AwlHistoricalPrice/getFullDownloadAjax/{id}"
            "?format=csv&decimal_separator=.&date_form=d/m/Y&startdate={since}&enddate={today}")

# base = cloture du 25 juin 2026, verifiee a la main. Si la source ne redonne
# plus cette valeur, on s'arrete : c'est qu'elle a change.
ASSETS = [
    {"k": "spx",  "src": "fred",     "id": "SP500",             "base": 7357.49,  "max_move": 0.15},
    {"k": "ndx",  "src": "fred",     "id": "NASDAQ100",         "base": 29440.32, "max_move": 0.15},
    {"k": "btc",  "src": "fred",     "id": "CBBTCUSD",          "base": 59778.75, "max_move": 0.40},
    {"k": "cac",  "src": "euronext", "id": "FR0003500008-XPAR", "base": 8431.61,  "max_move": 0.15},
    # Or : ETC adosse a de l'or physique, cote en dollars (Amundi Physical Gold)
    {"k": "gold", "src": "euronext", "id": "FR0013416716-XAMC", "base": 159.52,   "max_move": 0.15},
]

# Immobilier France : indice Notaires-Insee, publie chaque trimestre.
# A mettre a jour a la main (variation sur 1 an, trimestre concerne).
HOUSING_FR = {"k": "fr", "ret": -0.012, "q": "2026-Q3"}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/csv,*/*"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return r.read().decode("utf-8-sig", errors="replace")


def fred_series(series_id, since):
    out = {}
    for line in fetch(FRED.format(id=series_id, since=since)).splitlines()[1:]:
        parts = line.strip().split(",")
        if len(parts) != 2:
            continue
        try:
            datetime.date.fromisoformat(parts[0])
            out[parts[0]] = float(parts[1])
        except ValueError:
            continue          # jours feries : valeur vide ou "."
    return out


def euronext_series(code, since, today):
    out = {}
    for line in fetch(EURONEXT.format(id=code, since=since, today=today)).splitlines():
        p = line.split(";")
        if len(p) < 6 or len(p[0]) != 10 or p[0][2] != "/":
            continue
        try:
            d, m, y = p[0].split("/")
            date = datetime.date(int(y), int(m), int(d)).isoformat()
            out[date] = float(p[5])          # colonne Close
        except ValueError:
            continue
    return out


def check(asset, series):
    k = asset["k"]
    if len(series) < 20:
        raise RuntimeError(f"{k}: serie trop courte ({len(series)} valeurs)")
    base = series.get(START)
    if base is None or abs(base / asset["base"] - 1) > 0.0005:
        raise RuntimeError(f"{k}: valeur du {START} = {base}, attendu {asset['base']}")
    dates = sorted(series)
    for a, b in zip(dates[-15:], dates[-14:]):
        if series[a] <= 0 or series[b] <= 0:
            raise RuntimeError(f"{k}: valeur negative ou nulle")
        if abs(series[b] / series[a] - 1) > asset["max_move"]:
            raise RuntimeError(f"{k}: variation anormale entre {a} et {b}")


def build():
    today = datetime.datetime.now(datetime.timezone.utc).date()
    since = "2026-06-18"
    data = {}
    for a in ASSETS:
        if a["src"] == "fred":
            s = fred_series(a["id"], since)
        else:
            s = euronext_series(a["id"], since, today.isoformat())
        check(a, s)
        data[a["k"]] = s

    # Date commune : la derniere pour laquelle TOUTES les sources ont une cloture.
    end = min(max(s) for s in data.values())
    if end <= START:
        raise RuntimeError("pas encore de donnees apres la date de depart")
    end_date = datetime.date.fromisoformat(end)

    assets = []
    for a in ASSETS:
        s = data[a["k"]]
        last = max(d for d in s if d <= end)
        if (end_date - datetime.date.fromisoformat(last)).days > 5:
            raise RuntimeError(f"{a['k']}: derniere cloture trop ancienne ({last})")
        assets.append({"k": a["k"], "ret": round(s[last] / a["base"] - 1, 5)})

    # Immobilier Etats-Unis : indice Case-Shiller national, variation sur 1 an.
    housing = [dict(HOUSING_FR)]
    cs = fred_series("CSUSHPINSA", "2024-01-01")
    months = sorted(cs)
    last_m = months[-1]
    prev = f"{int(last_m[:4]) - 1}{last_m[4:]}"
    if prev not in cs:
        raise RuntimeError("Case-Shiller: mois de comparaison introuvable")
    us = cs[last_m] / cs[prev] - 1
    if not -0.3 < us < 0.3:
        raise RuntimeError("Case-Shiller: variation anormale")
    housing.append({"k": "us", "ret": round(us, 4), "m": last_m[:7]})

    return {"v": 1, "start": START, "end": end, "assets": assets, "housing": housing}


def main():
    old = None
    try:
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        pass

    try:
        new = build()
    except Exception as e:          # source en panne ou valeur suspecte
        print(f"ERREUR, bench.json non modifie : {e}")
        stale = True
        if old and old.get("end"):
            age = (datetime.datetime.now(datetime.timezone.utc).date()
                   - datetime.date.fromisoformat(old["end"])).days
            stale = age > 7
        return 1 if stale else 0   # on n'alerte que si les chiffres vieillissent

    if old and old.get("end", "") > new["end"]:
        print("La date commune a recule, bench.json non modifie.")
        return 0
    same = old and all(old.get(x) == new[x] for x in ("v", "start", "end", "assets", "housing"))
    if same:
        print(f"Rien de nouveau (au {new['end']}).")
        return 0
    new["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(new, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"bench.json mis a jour (au {new['end']}) :")
    for a in new["assets"]:
        print(f"  {a['k']:5s} {a['ret'] * 100:+.2f} %")
    return 0


if __name__ == "__main__":
    sys.exit(main())
