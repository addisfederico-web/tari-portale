"""Diagnosi delle delibere TARI in cui il lettore non trova tariffe.

Scarica un campione di delibere "nessuna_tariffa_riconosciuta" (senza nota MEF che spieghi l'assenza, di
comuni senza altre delibere lette) e, per ogni PDF, registra: pagine, pagine scansionate, pagine oltre i
limiti del lettore (MAX_PAGINE_TABELLE, MAX_PAGINE_OCR), pagine con parole chiave delle tariffe e forma
delle tabelle trovate. Il risultato (diagnosi/diagnosi_<anno>.csv e un riepilogo in diagnosi/README.md)
indica dove intervenire sul lettore.

Variabili: ANNO (default anno in corso), CAMPIONE (default 80), COMUNI (nomi separati da virgola: delibere di
questi comuni aggiunte al campione in ogni caso, anche se lette, per esaminare letture sbagliate).
"""

import csv
import datetime as dt
import os
import random
import re
import shutil
import tempfile
from collections import Counter

import requests

import estrai_tariffe_tari as et

ANNO = os.environ.get("ANNO") or str(dt.date.today().year)
CAMPIONE = int(os.environ.get("CAMPIONE") or 80)
OUT_DIR = "diagnosi"
PAROLE = {
    "quota_fissa": re.compile(r"quota\s+fiss", re.I),
    "quota_variabile": re.compile(r"quota\s+variab", re.I),
    "ka_kb": re.compile(r"\bK[ab]\b|\bK[cd]\b", re.I),
    "euro_mq": re.compile(r"€\s*/\s*m[q2²]|euro\s*/\s*m[q2²]|€/mq", re.I),
    "componenti": re.compile(r"componenti|occupanti", re.I),
    "utenze_domestiche": re.compile(r"utenz\w+\s+domestic", re.I),
}
COLONNE = [
    "comune", "provincia", "url", "file", "pagine", "pagine_scansionate", "pagine_oltre_tabelle",
    "scansionate_oltre_ocr", "pagine_parole_chiave", "pagine_chiave_oltre_limiti", "pagine_chiave_scansionate",
    "tabelle", "forme_tabelle", "tariffe_lette_ora", "causa_probabile",
]


def leggi(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def analizza(path):
    import pdfplumber

    info = {"pagine": 0, "scansionate": [], "chiave": [], "tabelle": 0, "forme": Counter()}
    with pdfplumber.open(path) as pdf:
        info["pagine"] = len(pdf.pages)
        for i, pg in enumerate(pdf.pages, start=1):
            t = pg.extract_text() or ""
            area = float(pg.width * pg.height) or 1.0
            area_img = sum(float(im.get("width", 0)) * float(im.get("height", 0)) for im in pg.images)
            if len(re.sub(r"\s+", "", t)) < 50 or area_img / area > 0.4:
                info["scansionate"].append(i)
            trovate = [k for k, r in PAROLE.items() if r.search(t)]
            if len(trovate) >= 2:
                info["chiave"].append(i)
            if i <= 80:
                for tab in pg.extract_tables():
                    info["tabelle"] += 1
                    righe = len(tab)
                    colonne = max((len(r) for r in tab), default=0)
                    info["forme"][f"{righe}x{colonne}"] += 1
    return info


def campione_pagine(path, pagine, dest):
    """Salva tabelle e testo delle pagine con le tariffe, per vedere com'è fatto il formato non letto."""
    import pdfplumber

    righe = []
    with pdfplumber.open(path) as pdf:
        for n in pagine[:3]:
            pg = pdf.pages[n - 1]
            righe.append(f"===== pagina {n}: testo =====")
            righe.append((pg.extract_text() or "")[:3000])
            for k, tab in enumerate(pg.extract_tables()):
                righe.append(f"----- pagina {n}, tabella {k + 1} ({len(tab)} righe) -----")
                for r in tab[:25]:
                    righe.append(" | ".join("" if c is None else str(c).replace("\n", "⏎") for c in r))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        f.write("\n".join(righe))


def causa(info, lette):
    oltre_tab = [p for p in info["chiave"] if p > et.MAX_PAGINE_TABELLE]
    scans_oltre = info["scansionate"][et.MAX_PAGINE_OCR:]
    if lette:
        return "letta_con_lettore_attuale"
    if info["chiave"] and oltre_tab:
        return "tariffe_oltre_pagina_limite"
    if len(info["scansionate"]) == info["pagine"] and info["pagine"] > et.MAX_PAGINE_OCR:
        return "scansione_lunga_oltre_limite_ocr"
    if scans_oltre:
        return "pagine_scansionate_oltre_limite_ocr"
    if info["scansionate"] and not info["chiave"]:
        return "scansione_ocr_non_riconosciuta"
    if info["chiave"] and info["tabelle"]:
        return "tabella_formato_non_riconosciuto"
    if info["chiave"]:
        return "testo_formato_non_riconosciuto"
    return "nessuna_tariffa_nel_documento"


def main():
    base = os.path.join(et.EXPORT_DIR, ANNO)
    riep = leggi(os.path.join(base, f"riepilogo_tariffe_tari_{ANNO}.csv"))
    link = {r["url_documento"]: r for r in leggi(os.path.join(base, f"link_delibere_tari_{ANNO}.csv"))}
    comuni_ok = {r["codice_catastale"] for r in riep if r["stato_estrazione"] == "ok"}
    candidati = [
        r for r in riep
        if r["stato_estrazione"] == "nessuna_tariffa_riconosciuta"
        and r["codice_catastale"] not in comuni_ok
        and not (link.get(r["url_delibera"], {}).get("note") or "").strip()
    ]
    random.seed(int(ANNO))
    campione = random.sample(candidati, min(CAMPIONE, len(candidati)))
    extra = {c.strip().upper() for c in (os.environ.get("COMUNI") or "").split(",") if c.strip()}
    campione += [r for r in riep if r["comune"].upper() in extra and r not in campione]
    print(f"{ANNO}: {len(candidati)} delibere candidate, campione {len(campione)}", flush=True)

    sess = requests.Session()
    sess.headers.update(et.HEADERS)
    righe = []
    for n, r in enumerate(campione, start=1):
        urls = [r["url_delibera"]] + [u for u in r["url_allegati"].split() if u]
        cartella = tempfile.mkdtemp(prefix="diag_")
        try:
            for i, url in enumerate(urls):
                dest = os.path.join(cartella, f"{i}.pdf")
                riga = {"comune": r["comune"], "provincia": r["provincia"], "url": r["url_delibera"],
                        "file": url.rsplit("nome=", 1)[-1]}
                if not et._scarica(sess, url, dest):
                    righe.append({**riga, "causa_probabile": "download_non_riuscito"})
                    continue
                try:
                    info = analizza(dest)
                except Exception as e:
                    righe.append({**riga, "causa_probabile": f"pdf_illeggibile:{type(e).__name__}"})
                    continue
                lette = 0
                if info["chiave"]:
                    try:
                        letture, _ = et._tariffe_pdf(dest)
                        lette = sum(1 for rr, _ in letture for t in rr if et.tt.plausibile(t))
                    except Exception:
                        pass
                chiave = info["chiave"]
                forzata = r["comune"].upper() in extra
                if chiave and (forzata or not lette) and sum(1 for p in chiave if p <= et.MAX_PAGINE_TABELLE):
                    try:
                        nome = f"{r['comune']}_{riga['file']}".replace("/", "_").replace(" ", "_")
                        campione_pagine(dest, [p for p in chiave if p <= et.MAX_PAGINE_TABELLE],
                                        os.path.join(OUT_DIR, f"pagine_{ANNO}", nome + ".txt"))
                    except Exception:
                        pass
                righe.append({
                    **riga,
                    "pagine": info["pagine"],
                    "pagine_scansionate": len(info["scansionate"]),
                    "pagine_oltre_tabelle": max(0, info["pagine"] - et.MAX_PAGINE_TABELLE),
                    "scansionate_oltre_ocr": max(0, len(info["scansionate"]) - et.MAX_PAGINE_OCR),
                    "pagine_parole_chiave": " ".join(map(str, chiave[:20])),
                    "pagine_chiave_oltre_limiti": sum(1 for p in chiave if p > et.MAX_PAGINE_TABELLE),
                    "pagine_chiave_scansionate": sum(1 for p in chiave if p in info["scansionate"]),
                    "tabelle": info["tabelle"],
                    "forme_tabelle": " ".join(f"{k}:{v}" for k, v in info["forme"].most_common(6)),
                    "tariffe_lette_ora": lette,
                    "causa_probabile": causa(info, lette),
                })
        finally:
            shutil.rmtree(cartella, ignore_errors=True)
        print(f"  {n}/{len(campione)} {r['comune']}: {righe[-1].get('causa_probabile') if righe else ''}", flush=True)

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, f"diagnosi_{ANNO}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLONNE, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(righe)
    # una causa per delibera: quella del file più promettente
    priorita = ["letta_con_lettore_attuale", "tariffe_oltre_pagina_limite", "pagine_scansionate_oltre_limite_ocr",
                "scansione_lunga_oltre_limite_ocr", "tabella_formato_non_riconosciuto",
                "testo_formato_non_riconosciuto", "scansione_ocr_non_riconosciuta"]
    per_delibera = {}
    for r in righe:
        c = r.get("causa_probabile", "")
        attuale = per_delibera.get(r["url"])
        rank = priorita.index(c) if c in priorita else 99
        if attuale is None or rank < attuale[0]:
            per_delibera[r["url"]] = (rank, c)
    conteggio = Counter(c for _, c in per_delibera.values())
    with open(os.path.join(OUT_DIR, "README.md"), "w", encoding="utf-8") as f:
        f.write(f"# Diagnosi TARI {ANNO}\n\n{len(candidati)} delibere senza tariffe lette (senza nota MEF, comune senza "
                f"altre delibere lette); campione di {len(campione)}, {len(righe)} file PDF.\n\n"
                "| causa probabile (per delibera) | delibere |\n|---|---|\n")
        for c, n in conteggio.most_common():
            f.write(f"| {c} | {n} |\n")
        f.write(f"\nDettaglio per file in `diagnosi_{ANNO}.csv`; tabelle e testo delle pagine con le tariffe non "
                f"lette in `pagine_{ANNO}/`.\n")
    print(conteggio)


if __name__ == "__main__":
    main()
