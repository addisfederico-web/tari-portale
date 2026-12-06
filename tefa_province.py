"""TEFA - tributo provinciale per l'esercizio delle funzioni di tutela, protezione e igiene
dell'ambiente (art. 19 D.Lgs. 504/1992), l'addizionale provinciale applicata sulla TARI.

Fonte: delibere di province e città metropolitane pubblicate dal Dipartimento delle Finanze (MEF)
nella sezione "Tributi provinciali - Regolamenti e tariffe: ricerca per singola provincia".
Per ogni provincia e anno con atti pubblicati si leggono gli atti TEFA, si scaricano i PDF e si cerca
la misura (percentuale sulla TARI) nel testo, con OCR per le scansioni. I PDF non vengono conservati.
Dal 2020 la misura è il 5% se la provincia non ne delibera una diversa (D.M. 1° luglio 2020).

Uscita (UTF-8, separatore ';' come gli altri file del repository):
  export_tari/tefa/atti_tefa.csv     un atto TEFA per riga, con link e misura trovata
  export_tari/tefa/tefa_province.csv misura per provincia e anno (da delibera o predefinita 5%)
  export_tari/tefa/stato_tefa.json   atti già elaborati
"""
from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import requests

SITO = "https://www.finanze.gov.it"
RICERCA = SITO + "/it/fiscalita/fiscalita-regionale-e-locale/Tributi-provinciali/regolamenti-e-tariffericerca/ricerca-delibere-e-regolamenti-per-singola-provincia/"
OUT = Path("export_tari") / "tefa"
STATO = OUT / "stato_tefa.json"
VERSIONE_LETTURA = 3
MISURA_PREDEFINITA = "5"
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                  "Accept-Language": "it-IT,it;q=0.9"})
MESI = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6, "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}


def get(url: str, **kw) -> requests.Response:
    for n in range(4):
        try:
            r = S.get(url, timeout=120, **kw)
            if r.status_code == 200:
                return r
        except requests.RequestException:
            pass
        time.sleep(5 * (n + 1))
    raise RuntimeError(f"download fallito: {url}")


def data_iso(t: str) -> str:
    m = re.search(r"\w{3} (\w{3}) (\d\d) [\d:]+ \w+ (\d{4})", t)
    return f"{m.group(3)}-{MESI.get(m.group(1), 0):02d}-{m.group(2)}" if m else ""


def elenco_province() -> list[tuple[str, str, str]]:
    html = get(RICERCA).text
    m = re.search(r"var regProvs = JSON\.parse\('(.*?)'\);", html, re.S)
    dati = json.loads(m.group(1).replace("\\'", "'"))
    out = []
    for reg in dati.values():
        for prov in reg["provs"].values():
            for d in prov["dates"]:
                if int(d["numFound"]) > 0:
                    out.append((reg["label"], prov["label"], d["label"]))
    return out


def atti(regione: str, provincia: str, anno: str) -> list[dict]:
    html = get(RICERCA, params={"r": regione, "p": provincia, "a": anno}).text
    i = html.find("list-tributi-prov")
    blocco = html[i:html.find("const resType", i)] if i > 0 else ""
    pezzi = re.split(r"(?=Delibera (?:Tariffaria|approvativa del regolamento)\s+n\.)", blocco)
    out = []
    for p in pezzi[1:]:
        testo = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", p))
        tributo = (re.search(r"Tributo:\s*(.*?)\s*Note di Pubblicazione", testo) or [None, ""])[1]
        if "TEFA" not in tributo.upper():
            continue
        tipo = "delibera tariffaria" if testo.startswith("Delibera Tariffaria") else "regolamento"
        num = re.search(r"n\.\s*(\S+)\s+del\s+(.+?\d{4})", testo)
        pub = re.search(r"Data di pubblicazione:\s*(.+?\d{4})", testo)
        pdf = [SITO + h if h.startswith("/") else h for h in re.findall(r'href="([^"]+\.pdf)"', p, re.I)]
        out.append({"anno": anno, "regione": regione.title(), "provincia": provincia.title(), "tributo": tributo,
                    "tipo_atto": tipo, "numero": num.group(1) if num else "", "data_atto": data_iso(num.group(2)) if num else "",
                    "data_pubblicazione": data_iso(pub.group(1)) if pub else "", "url_documento": pdf[0] if pdf else "",
                    "altri_documenti": " ".join(pdf[1:])})
    return out


def testo_pdf(contenuto: bytes) -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "a.pdf"
        f.write_bytes(contenuto)
        t = subprocess.run(["pdftotext", "-layout", str(f), "-"], capture_output=True, text=True).stdout
        if len(t.strip()) > 200:
            return t, "testo"
        subprocess.run(["pdftoppm", "-r", "200", "-l", "4", "-png", str(f), str(Path(d) / "p")], capture_output=True)
        ocr = ""
        for img in sorted(Path(d).glob("p*.png")):
            ocr += subprocess.run(["tesseract", str(img), "-", "-l", "ita"], capture_output=True, text=True).stdout
        return ocr, "ocr"


def misura(t: str) -> str:
    """Cerca la percentuale TEFA: un numero tra 0 e 5 seguito da % o 'per cento', vicino alle parole del tributo.
    Esclude i limiti di legge citati negli atti ("non inferiore all'1 per cento né superiore al 5 per cento")."""
    t = re.sub(r"\s+", " ", t)
    chiavi = [m.start() for m in re.finditer(r"TEFA|T\.E\.F\.A|tutela,? protezione|igiene dell.ambiente|tributo provinciale", t, re.I)]
    rx = re.compile(r"(?<![\d,.])(\d(?:[,.]\d{1,2})?)\s*(?:%|per\s*cento|percento)", re.I)
    limite = re.compile(r"(inferiore|superiore|minim|massim|non oltre|fino a un massimo|tra (?:l.|il )?$|dall.$|range)", re.I)
    for k in chiavi or [0]:
        for m in rx.finditer(t, max(0, k - 400), k + 900):
            prima = t[max(0, m.start() - 45):m.start()]
            dopo = t[m.end():m.end() + 45]
            secondo_estremo = re.search(r"\d\s*(?:%|per\s*cento)\s*(?:e|ed|a|al|né|ne)\s*(?:superiore\s+)?(?:il|al|l.)?\s*$", prima, re.I)
            frase = t[max(0, m.start() - 150):m.start()]
            frase = re.split(r"[.;]\s", frase)[-1] + t[m.start():m.end() + 40]
            contesto = frase
            if re.search(r"commission|compens|riversament|al netto", contesto, re.I):
                continue  # es. "commissione spettante al comune nella misura dello 0,30 per cento"
            if limite.search(prima) or secondo_estremo or re.match(r"\s*(?:né|ne|e|a|al)\s+(?:superiore\s+)?(?:al|il)?\s*5\s*(?:%|per\s*cento)", dopo, re.I):
                continue
            v = float(m.group(1).replace(",", "."))
            if 0 < v <= 5:
                return f"{v:g}"
    return ""


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    stato = json.loads(STATO.read_text(encoding="utf-8")) if STATO.exists() else {}
    if stato.get("_versione") != VERSIONE_LETTURA:  # regole di lettura cambiate: rilegge i documenti
        stato = {"_versione": VERSIONE_LETTURA}
    tutti = []
    for regione, provincia, anno in elenco_province():
        try:
            for a in atti(regione, provincia, anno):
                chiave = a["url_documento"] or f"{provincia}-{anno}-{a['numero']}"
                if chiave in stato:
                    a.update(stato[chiave])
                elif a["url_documento"]:
                    try:
                        t, modo = testo_pdf(get(a["url_documento"]).content)
                        stato[chiave] = {"misura_percento": misura(t), "modalita_estrazione": modo}
                    except Exception as e:
                        stato[chiave] = {"misura_percento": "", "modalita_estrazione": f"errore: {str(e)[:60]}"}
                    a.update(stato[chiave])
                    time.sleep(1)
                tutti.append(a)
        except Exception as e:
            print(f"  {provincia} {anno}: {str(e)[:100]}")
        time.sleep(0.5)
    campi = ["anno", "regione", "provincia", "tributo", "tipo_atto", "numero", "data_atto", "data_pubblicazione",
             "misura_percento", "modalita_estrazione", "url_documento", "altri_documenti"]
    tutti.sort(key=lambda a: (a["provincia"], a["anno"], a["data_atto"]))
    with (OUT / "atti_tefa.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campi, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(tutti)
    # misura per provincia e anno: l'ultima delibera tariffaria con misura trovata; altrimenti 5% (predefinita)
    province = sorted({(a["regione"], a["provincia"]) for a in tutti} |
                      {(r.title(), p.title()) for r, p, _ in elenco_province()})
    anni = range(2021, date.today().year + 2)
    righe_out = []
    for reg, prov in province:
        serie = []
        for anno in anni:
            cand = [a for a in tutti if a["provincia"] == prov and int(a["anno"]) <= anno and a.get("misura_percento")
                    and a["tipo_atto"] == "delibera tariffaria"]
            if cand:
                c = max(cand, key=lambda a: (a["anno"], a["data_atto"]))
                fonte = "delibera" if int(c["anno"]) == anno else f"delibera {c['anno']} (confermata)"
                serie.append([anno, reg, prov, c["misura_percento"], fonte, c["url_documento"]])
            else:
                serie.append([anno, reg, prov, MISURA_PREDEFINITA, "predefinita (nessuna delibera pubblicata)", ""])
        # misura letta automaticamente dal PDF diversa sia dall'anno prima sia dall'anno dopo: da controllare a mano
        for i, r in enumerate(serie):
            prima = serie[i - 1][3] if i > 0 else None
            dopo = serie[i + 1][3] if i + 1 < len(serie) else None
            sospetta = r[4] == "delibera" and str(r[3]) != str(MISURA_PREDEFINITA) and \
                str(r[3]) != str(prima) and str(r[3]) != str(dopo)
            righe_out.append(r + ["si" if sospetta else ""])
    with (OUT / "tefa_province.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["anno", "regione", "provincia", "misura_percento", "fonte", "url_documento", "da_verificare"])
        w.writerows(righe_out)
    STATO.write_text(json.dumps(stato, indent=1, ensure_ascii=False), encoding="utf-8")
    trovate = sum(1 for a in tutti if a.get("misura_percento"))
    print(f"atti TEFA: {len(tutti)}, con misura letta: {trovate}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
