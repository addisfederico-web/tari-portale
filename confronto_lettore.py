"""Controllo del lettore aggiornato su delibere già lette: evita che una modifica peggiori i casi che funzionavano.

Rilegge un campione di delibere con stato "ok" e confronta le tariffe domestiche (serie principale, per
numero di componenti) e il numero di tariffe non domestiche con quelle salvate nel CSV. Scrive
diagnosi/confronto_<anno>.csv e aggiunge un riepilogo a diagnosi/README.md.

Variabili: ANNO (default anno in corso), CONFRONTO (default 60).
"""

import csv
import datetime as dt
import os
import random
from collections import Counter, defaultdict

import estrai_tariffe_tari as et

ANNO = os.environ.get("ANNO") or str(dt.date.today().year)
N = int(os.environ.get("CONFRONTO") or 60)


def leggi(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def serie(righe):
    dom = {}
    for r in righe:
        if r["tipo_utenza"] == "domestica" and r.get("serie_principale", "si") == "si" and str(r["componenti"]).isdigit():
            dom.setdefault(int(r["componenti"]), (round(float(r["quota_fissa"] or 0), 4), round(float(r["quota_variabile"] or 0), 2)))
    nd = sum(1 for r in righe if r["tipo_utenza"] == "non_domestica")
    return dom, nd


def main():
    base = os.path.join(et.EXPORT_DIR, ANNO)
    riep = [r for r in leggi(os.path.join(base, f"riepilogo_tariffe_tari_{ANNO}.csv")) if r["stato_estrazione"] == "ok"]
    salvate = defaultdict(list)
    for t in leggi(os.path.join(base, f"tariffe_tari_{ANNO}.csv")):
        salvate[t["url_delibera"]].append(t)
    link = {r["url_documento"]: r for r in leggi(os.path.join(base, f"link_delibere_tari_{ANNO}.csv"))}
    random.seed(int(ANNO) + 1)
    campione = random.sample(riep, min(N, len(riep)))
    righe, esiti = [], Counter()
    for n, r in enumerate(campione, start=1):
        atto = link.get(r["url_delibera"])
        if not atto:
            continue
        esito = et._elabora_delibera(atto)
        if esito is None:
            esiti["download_non_riuscito"] += 1
            continue
        nuove = [{k: ("" if v is None else v) for k, v in t.items()} for t in esito["tariffe"]]
        prima_dom, prima_nd = serie(salvate[r["url_delibera"]])
        dopo_dom, dopo_nd = serie(nuove)
        if prima_dom == dopo_dom and prima_nd == dopo_nd:
            stato = "uguale"
        elif len(dopo_dom) > len(prima_dom) or (len(dopo_dom) == len(prima_dom) and dopo_nd > prima_nd):
            stato = "piu_tariffe"
        elif len(dopo_dom) < len(prima_dom) or dopo_nd < prima_nd:
            stato = "meno_tariffe"
        else:
            stato = "valori_diversi"
        esiti[stato] += 1
        dettaglio = ""
        if stato != "uguale":
            dettaglio = " || ".join(
                f"{t['tipo_utenza']}|{t.get('componenti', '')}|{t.get('categoria_codice', '')}|{t['descrizione'][:60]}|"
                f"{t['quota_fissa_raw']}|{t['quota_variabile_raw']}|{t['modalita_estrazione']}|{t.get('serie_principale', '')}|"
                f"{str(t['file_fonte']).rsplit('nome=', 1)[-1]}"
                for t in nuove
            )
            prima_nd_cat = sorted({t["categoria_codice"] for t in salvate[r["url_delibera"]] if t["tipo_utenza"] == "non_domestica"})
            dettaglio = f"categorie non domestiche prima: {' '.join(prima_nd_cat)} || {dettaglio}"
        righe.append({"comune": r["comune"], "url_delibera": r["url_delibera"], "esito": stato, "dettaglio": dettaglio,
                      "domestiche_prima": prima_dom, "domestiche_dopo": dopo_dom,
                      "non_domestiche_prima": prima_nd, "non_domestiche_dopo": dopo_nd})
        print(f"  {n}/{len(campione)} {r['comune']}: {stato}", flush=True)
    os.makedirs("diagnosi", exist_ok=True)
    with open(os.path.join("diagnosi", f"confronto_{ANNO}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["comune", "url_delibera", "esito", "domestiche_prima", "domestiche_dopo",
                                          "non_domestiche_prima", "non_domestiche_dopo", "dettaglio"], delimiter=";")
        w.writeheader()
        w.writerows(righe)
    with open(os.path.join("diagnosi", "README.md"), "a", encoding="utf-8") as f:
        f.write(f"\n## Confronto del lettore {et.VERSIONE_LETTORE} su {len(campione)} delibere già lette\n\n"
                "| esito | delibere |\n|---|---|\n")
        for k, v in esiti.most_common():
            f.write(f"| {k} | {v} |\n")
        f.write(f"\nDettaglio in `confronto_{ANNO}.csv`.\n")
    print(esiti)


if __name__ == "__main__":
    main()
