"""Serie storica delle tariffe TARI domestiche per comune, pronta per i grafici.

Legge export_tari/<anno>/riepilogo_tariffe_tari_<anno>.csv e tariffe_tari_<anno>.csv di tutti gli anni e
scrive export_tari/serie/tari_domestiche_comuni.csv: una riga per comune, anno e numero di componenti
(1-6), con le tariffe valide in quell'anno e la loro origine:

- delibera: tariffe lette da una delibera dell'anno (la più recente, se più d'una)
- conferma: la delibera dell'anno conferma le tariffe di un anno precedente
- inapplicabili: le tariffe dell'anno sono state approvate oltre il termine, valgono quelle dell'anno prima
- ultimo_anno_disponibile: nessuna delibera utile nell'anno, si usano le ultime tariffe note (al massimo
  di 3 anni prima: oltre, l'anno resta senza tariffe)
- corrispettiva: TARI puntuale fissata dal gestore, tariffe non presenti nelle delibere comunali

Il link alla delibera di ogni anno è in riepilogo_tariffe_tari_<anno_tariffe>.csv.

spesa_annua_80mq = quota fissa x 80 m² + quota variabile: un indicatore semplice per confrontare comuni e anni
(senza TEFA, riduzioni e tributi provinciali).
"""

import csv
import datetime as dt
import glob
import os
from collections import defaultdict
from datetime import datetime

EXPORT_DIR = "export_tari"
OUT = os.path.join(EXPORT_DIR, "serie", "tari_domestiche_comuni.csv")
MAX_ANNI_RIPIEGO = 3
COLONNE = [
    "codice_catastale", "comune", "provincia", "anno", "componenti", "quota_fissa", "quota_variabile",
    "spesa_annua_80mq", "anno_tariffe", "origine",
]


def leggi(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def data(d):
    try:
        return datetime.strptime(d, "%d/%m/%Y")
    except (ValueError, TypeError):
        return datetime.min


def numero(v):
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def main():
    anni = sorted(os.path.basename(d) for d in glob.glob(os.path.join(EXPORT_DIR, "2*")) if os.path.basename(d).isdigit())
    riep = defaultdict(list)          # (comune, anno) -> delibere
    tariffe = defaultdict(list)       # url_delibera -> righe domestiche
    anagrafica = {}
    for anno in anni:
        for r in leggi(os.path.join(EXPORT_DIR, anno, f"riepilogo_tariffe_tari_{anno}.csv")):
            riep[(r["codice_catastale"], anno)].append(r)
            anagrafica[r["codice_catastale"]] = (r["comune"], r["provincia"], r["regione"])
        for t in leggi(os.path.join(EXPORT_DIR, anno, f"tariffe_tari_{anno}.csv")):
            if t["tipo_utenza"] == "domestica" and t["componenti"].isdigit() and 1 <= int(t["componenti"]) <= 6:
                tariffe[t["url_delibera"]].append(t)

    def tariffe_delibera(url):
        """Una riga per numero di componenti: la serie principale, o la prima lettura se manca il campo."""
        per_comp = {}
        for t in tariffe.get(url, []):
            c = int(t["componenti"])
            if c not in per_comp or (t.get("serie_principale") == "si" and per_comp[c].get("serie_principale") != "si"):
                per_comp[c] = t
        return per_comp

    risolte = {}  # (comune, anno) -> (per_comp, anno_tariffe, origine, url)

    def risolvi(comune, anno, profondita=0):
        if (comune, anno) in risolte:
            return risolte[(comune, anno)]
        delibere = riep.get((comune, anno), [])
        esito = None
        valide = [d for d in delibere if d["stato_estrazione"] == "ok" and tariffe_delibera(d["url_delibera"])]
        if valide:
            d = max(valide, key=lambda d: data(d["data_delibera"]))
            esito = (tariffe_delibera(d["url_delibera"]), anno, "delibera", d["url_delibera"])
        elif profondita < 15:
            rinvii = [d for d in delibere if d["stato_estrazione"] in ("conferma_anno_precedente", "tariffe_inapplicabili")
                      and d.get("anno_tariffe_confermate", "") and d["anno_tariffe_confermate"] < anno]
            if rinvii:
                d = max(rinvii, key=lambda d: data(d["data_delibera"]))
                base = risolvi(comune, d["anno_tariffe_confermate"], profondita + 1)
                if base and base[0]:
                    origine = "inapplicabili" if d["stato_estrazione"] == "tariffe_inapplicabili" else "conferma"
                    esito = (base[0], base[1], origine, base[3])
        if esito is None and any(d["stato_estrazione"] == "tariffa_corrispettiva" for d in delibere):
            esito = ({}, "", "corrispettiva", "")
        if esito is None and profondita < 15:
            precedente = str(int(anno) - 1)
            if precedente >= anni[0]:
                base = risolvi(comune, precedente, profondita + 1)
                if base and base[0] and int(anno) - int(base[1]) <= MAX_ANNI_RIPIEGO:
                    esito = (base[0], base[1], "ultimo_anno_disponibile", base[3])
        risolte[(comune, anno)] = esito
        return esito

    righe = []
    for comune in sorted(anagrafica):
        nome, prov, reg = anagrafica[comune]
        for anno in anni:
            esito = risolvi(comune, anno)
            if not esito:
                continue
            # anni futuri (il prossimo anno): solo i comuni che hanno già deliberato
            if int(anno) > dt.date.today().year and esito[2] not in ("delibera", "conferma", "inapplicabili"):
                continue
            per_comp, anno_tariffe, origine, url = esito
            if not per_comp:
                righe.append({"codice_catastale": comune, "comune": nome, "provincia": prov, "regione": reg,
                              "anno": anno, "origine": origine})
                continue
            for c in sorted(per_comp):
                t = per_comp[c]
                fissa, var = numero(t["quota_fissa"]), numero(t["quota_variabile"])
                spesa = round(fissa * 80 + var, 2) if fissa is not None and var is not None else ""
                righe.append({
                    "codice_catastale": comune, "comune": nome, "provincia": prov, "regione": reg, "anno": anno,
                    "componenti": c, "quota_fissa": t["quota_fissa"], "quota_variabile": t["quota_variabile"],
                    "spesa_annua_80mq": spesa, "anno_tariffe": anno_tariffe, "origine": origine, "url_delibera": url,
                })
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLONNE, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(righe)
    conteggio = defaultdict(int)
    for r in righe:
        conteggio[(r["anno"], r["origine"])] += 1
    print(f"Serie TARI: {len(righe)} righe, {len(anagrafica)} comuni")
    for anno in anni:
        print(anno, {o: n for (a, o), n in sorted(conteggio.items()) if a == anno})


if __name__ == "__main__":
    main()
