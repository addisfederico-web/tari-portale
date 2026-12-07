"""Link di delibere e regolamenti degli "altri tributi" (TARI, imposta di soggiorno, canone unico, ...)
pubblicati dal MEF (sezione nuova_at), per comune e anno.

Per ogni atto vengono risolti i link con key (una sola richiesta per comune, anno e tipo di atto)
del documento principale, della variante AM e degli allegati AT1, AT2, AT3, ...
"""

import concurrent.futures
import csv
import datetime
import io
import json
import os
import re
import threading
import time
from urllib.parse import unquote, urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

HOST = "https://www1.finanze.gov.it"
BASE_PATH = "/finanze2/dipartimentopolitichefiscali/fiscalitalocale/nuova_at/"
BASE_DIR_URL = HOST + BASE_PATH
CSV_ENDPOINT = BASE_DIR_URL + "dati/download_csv_nuova_at.php"
DOWNLOAD_LIB_URL = BASE_DIR_URL + "download_lib.php"
RISULTATO_URL = BASE_DIR_URL + "risultato.htm"

INDICI_DIR = "indici_tari_csv"
EXPORT_DIR = "export_tari"
MANIFEST_DIR = "manifest_tari"
DEFAULT_WORKERS = 6
NUMERO_ALLEGATI_CSV = 3  # colonne url_allegato_at1..at3; gli eventuali successivi in "altri_allegati"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
    "Referer": BASE_DIR_URL + "sceltaregione.htm",
}

MAPPA_PAGINA_REGIONE = {
    "abruzzo": "abruzzo.htm",
    "basilicata": "basilicata.htm",
    "calabria": "calabria.htm",
    "campania": "campania.htm",
    "emilia romagna": "emiliaromagna.htm",
    "emilia-romagna": "emiliaromagna.htm",
    "friuli venezia giulia": "friuli.htm",
    "friuli-venezia giulia": "friuli.htm",
    "lazio": "lazio.htm",
    "liguria": "liguria.htm",
    "lombardia": "lombardia.htm",
    "marche": "marche.htm",
    "molise": "molise.htm",
    "piemonte": "piemonte.htm",
    "puglia": "puglia.htm",
    "sardegna": "sardegna.htm",
    "sicilia": "sicilia.htm",
    "toscana": "toscana.htm",
    "trentino alto adige": "trentino.htm",
    "trentino-alto adige": "trentino.htm",
    "umbria": "umbria.htm",
    "valle d'aosta": "valledaosta.htm",
    "valle daosta": "valledaosta.htm",
    "veneto": "veneto.htm",
}

TIPI_ATTO = {"R": "regolamenti", "D": "delibere"}

COLONNE_CSV = [
    "codice_catastale",
    "comune",
    "provincia",
    "regione",
    "anno",
    "tributo",
    "numero_atto",
    "data_atto",
    "data_pubblicazione",
    "nome_file_principale",
    "url_documento",
    "url_variante_am",
] + [f"url_allegato_at{i}" for i in range(1, NUMERO_ALLEGATI_CSV + 1)] + [
    "altri_allegati",
    "note",
]

_THREAD_LOCAL = threading.local()
_LOCK = threading.Lock()
_CACHE_LINK_COMUNE: dict[tuple[str, str], dict[str, str]] = {}
_SCADENZA: float = 0.0
_DIAGNOSTICA_STAMPATA = False


def get_session() -> requests.Session:
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=1)
        sess.mount("https://", adapter)
        sess.headers.update(HEADERS)
        _THREAD_LOCAL.session = sess
    return sess


def _get_ci(row: dict, *candidates: str) -> str:
    lowered = {(k or "").strip().upper(): (v or "").strip() for k, v in row.items()}
    for cand in candidates:
        val = lowered.get(cand.upper(), "")
        if val:
            return val
    return ""


def leggi_intero_env(nome_var: str, predefinito: int) -> int:
    try:
        val = int((os.environ.get(nome_var) or "").strip())
        return val if val > 0 else predefinito
    except ValueError:
        return predefinito


def risolvi_anni_target() -> list[str]:
    raw = (os.environ.get("ANNI_TARI") or "").strip()
    anni = [a for a in re.split(r"[\s,;]+", raw) if a]
    if anni:
        return anni
    anno_corrente = datetime.date.today().year
    return [str(y) for y in range(anno_corrente + 1, 2013, -1)]


def _manifest_anno(anno: str) -> str:
    return os.path.join(MANIFEST_DIR, f"{anno}.json")


def load_manifest(anni: list[str]) -> dict:
    """Un file per anno: i run dei diversi anni girano in parallelo senza toccare gli stessi file."""
    atti = {}
    for anno in anni:
        if os.path.exists(_manifest_anno(anno)):
            with open(_manifest_anno(anno), "r", encoding="utf-8") as f:
                atti.update(json.load(f).get("atti", {}))
    return {"atti": atti}


def save_manifest(manifest: dict) -> None:
    per_anno: dict[str, dict] = {}
    for chiave, atto in manifest["atti"].items():
        per_anno.setdefault(chiave.split("|")[1], {})[chiave] = atto
    with _LOCK:
        os.makedirs(MANIFEST_DIR, exist_ok=True)
        for anno, atti in per_anno.items():
            tmp_path = f"{_manifest_anno(anno)}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump({"atti": atti}, f, indent=1, ensure_ascii=False, sort_keys=True)
            os.replace(tmp_path, _manifest_anno(anno))


def nomi_pdf_riga(row: dict) -> list[str]:
    """Tutti i nomi di file PDF citati nella riga dell'indice (documento, AM, allegati)."""
    nomi: list[str] = []
    for valore in row.values():
        for parte in re.split(r"[,;\s|]+", valore or ""):
            nome = parte.strip().strip('"').strip("'")
            if nome.lower().endswith(".pdf") and nome not in nomi:
                nomi.append(nome)
    return nomi


def classifica_file(nomi: list[str]) -> tuple[str, str]:
    """(principale, variante_am) tra i nomi di file dell'indice.

    Convenzione MEF: "<id>_xIMUNIC-<...>d.pdf" è il documento, "...AM.pdf" la sua variante
    (nell'indice dei regolamenti le colonne NOME_DOCO/NOME_DOCAM non seguono un ordine fisso).
    Se esiste solo la variante AM, diventa il documento principale.
    """
    am = next((n for n in nomi if n[:-4].upper().endswith("AM")), "")
    altri = [n for n in nomi if n != am]
    if altri:
        return altri[0], am
    return am, ""


def link_documenti_comune(anno: str, regione: str, pr: str, cc: str) -> dict[str, str]:
    """Una sola POST a risultato.htm per (anno, comune), tutti i tributi e tipi di atto: {nome_file: url_con_key}.

    Campi del modulo MEF nuova_at (sceltaanno.htm): annosel, tipo_trib ("tutti" o codice tributo), lista, r,
    pagina, cm, pr, cc, DOWNLOAD.
    """
    global _DIAGNOSTICA_STAMPATA
    chiave = (anno, cc)
    with _LOCK:
        if chiave in _CACHE_LINK_COMUNE:
            return _CACHE_LINK_COMUNE[chiave]

    payload = {
        "tipo_trib": "tutti",
        "lista": "1",
        "r": "1",
        "pagina": MAPPA_PAGINA_REGIONE.get((regione or "").lower().strip(), "sceltaregione.htm"),
        "cm": "",
        "pr": pr,
        "cc": cc,
        "annosel": anno,
        "DOWNLOAD": "Procedi",
    }
    links: dict[str, str] = {}
    try:
        r = get_session().post(RISULTATO_URL, data=payload, timeout=25)
        r.raise_for_status()
        r.encoding = "latin-1"
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            m = re.search(r"[?&]nome=([^&]+)", href)
            if "download_lib.php" in href and m:
                links[unquote(m.group(1)).strip()] = urljoin(RISULTATO_URL, href)
        if not links and not _DIAGNOSTICA_STAMPATA:
            _DIAGNOSTICA_STAMPATA = True
            testo = re.sub(r"\s+", " ", soup.get_text(" "))[:600]
            print(f"  [diagnostica] nessun link in risultato.htm per {cc} {anno}: {testo}", flush=True)
    except Exception as e:
        print(f"  [diagnostica] risultato.htm non raggiungibile per {cc} {anno}: {e}", flush=True)
        return {}

    with _LOCK:
        _CACHE_LINK_COMUNE[chiave] = links
    return links


def url_file(links: dict[str, str], nome: str) -> str:
    if not nome:
        return ""
    if nome in links:
        return links[nome]
    for n, url in links.items():
        if n.lower() == nome.lower():
            return url
    return ""


def file_collegati(principale: str, nomi_indice: list[str], links: dict[str, str]) -> tuple[str, list[str]]:
    """(variante_am, allegati) di un atto.

    Gli allegati compaiono solo nella pagina del comune, non nell'indice: hanno il nome del documento
    seguito da "-at<n>" (es. 453965_DIMUNIC-01pe26a120d-at1.pdf). La variante AM ha "AM" al posto della "d" finale.
    """
    base = principale[:-4]
    am = next((n for n in nomi_indice if n != principale and n[:-4].upper().endswith("AM")), "")
    if not am and base.lower().endswith("d"):
        candidato = f"{base[:-1]}AM.pdf".lower()
        am = next((n for n in links if n.lower() == candidato), "")
    allegati: list[tuple[int, str]] = []
    pattern = re.compile(re.escape(base) + r"[-_]?at(\d+)\.pdf$", flags=re.IGNORECASE)
    for nome in set(links) | set(nomi_indice):
        m = pattern.match(nome)
        if m:
            allegati.append((int(m.group(1)), nome))
    return am, [n for _, n in sorted(allegati)]


def risolvi_atto(task: dict) -> dict | None:
    if _SCADENZA and time.time() > _SCADENZA:
        return None
    links = link_documenti_comune(task["anno"], task["regione"], task["provincia"], task["codice_catastale"])
    record = {k: v for k, v in task.items() if k not in ("tipo", "_nomi")}
    principale = classifica_file(task["_nomi"])[0]
    am, allegati = file_collegati(principale, task["_nomi"], links)
    record["nome_file_principale"] = principale
    record["url_documento"] = url_file(links, principale)
    record["url_variante_am"] = url_file(links, am)
    url_allegati = [url_file(links, n) for n in allegati]
    for i in range(NUMERO_ALLEGATI_CSV):
        record[f"url_allegato_at{i + 1}"] = url_allegati[i] if i < len(url_allegati) else ""
    record["altri_allegati"] = " ".join(u for u in url_allegati[NUMERO_ALLEGATI_CSV:] if u)
    record["link_completi"] = bool(record["url_documento"]) and all(url_allegati) and (not am or bool(record["url_variante_am"]))
    return record


def scarica_indice(anno: str, tipo_cod: str) -> list[dict] | None:
    try:
        r = get_session().get(CSV_ENDPOINT, params={"tipo": tipo_cod, "anno": anno}, timeout=90)
        r.raise_for_status()
    except Exception as e:
        print(f"  Indice {TIPI_ATTO[tipo_cod]} {anno} non disponibile: {e}", flush=True)
        return None
    raw = r.content
    if len(raw) < 100 or b"CODICE_CATASTALE" not in raw[:1000]:
        print(f"  Nessun dato valido nell'indice {TIPI_ATTO[tipo_cod]} {anno}", flush=True)
        return None
    os.makedirs(INDICI_DIR, exist_ok=True)
    with open(os.path.join(INDICI_DIR, f"tari_{TIPI_ATTO[tipo_cod]}_{anno}.csv"), "wb") as f:
        f.write(raw)
    return list(csv.DictReader(io.StringIO(raw.decode("latin-1", errors="replace")), delimiter=";"))


def salva_csv_anno(tipo_cod: str, anno: str, atti: dict) -> None:
    anno_dir = os.path.join(EXPORT_DIR, anno)
    os.makedirs(anno_dir, exist_ok=True)
    righe = sorted(
        (v for k, v in atti.items() if k.startswith(f"{tipo_cod}|{anno}|")),
        key=lambda x: (x.get("codice_catastale", ""), x.get("tributo", ""), x.get("nome_file_principale", "")),
    )
    path = os.path.join(anno_dir, f"link_{TIPI_ATTO[tipo_cod]}_tari_{anno}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLONNE_CSV, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(righe)


def main():
    global _SCADENZA
    anni = risolvi_anni_target()
    manifest = load_manifest(anni)
    atti = manifest["atti"]
    workers = leggi_intero_env("SCRAPER_WORKERS", DEFAULT_WORKERS)
    max_minuti = leggi_intero_env("MAX_MINUTI_SCRAPER", 0)
    _SCADENZA = time.time() + max_minuti * 60 if max_minuti else 0.0
    completo = True

    print(f"Anni: {', '.join(anni)} | workers={workers}", flush=True)

    for anno in anni:
        for tipo_cod in ("R", "D"):
            righe = scarica_indice(anno, tipo_cod)
            if righe is None:
                continue
            if righe:
                print(f"[{anno} {TIPI_ATTO[tipo_cod]}] colonne indice: {';'.join(righe[0].keys())}", flush=True)

            tasks = []
            for row in righe:
                cc = _get_ci(row, "CODICE_CATASTALE")
                nomi = nomi_pdf_riga(row)
                if not cc or not nomi:
                    continue
                principale = classifica_file(nomi)[0]
                chiave = f"{tipo_cod}|{anno}|{cc}|{principale}"
                if atti.get(chiave, {}).get("link_completi"):
                    continue
                tasks.append({
                    "_chiave": chiave,
                    "_nomi": nomi,
                    "tipo": tipo_cod,
                    "codice_catastale": cc,
                    "comune": _get_ci(row, "COMUNE"),
                    "provincia": _get_ci(row, "PR", "PROVINCIA"),
                    "regione": _get_ci(row, "REGIONE"),
                    "anno": anno,
                    "tributo": _get_ci(row, "DESCRIZIONE_TRIBUTO", "TRIBUTO"),
                    "numero_atto": _get_ci(row, "NUMERO"),
                    "data_atto": _get_ci(row, "DATA_REGOLAMENTO", "DATA_DELIBERA", "DATA_ATTO"),
                    "data_pubblicazione": _get_ci(row, "DATA_PUBBLICAZIONE"),
                    "note": _get_ci(row, "NOTE"),
                })

            risolti = 0
            if tasks:
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                    for rec in ex.map(risolvi_atto, tasks):
                        if rec is None:
                            continue
                        atti[rec.pop("_chiave")] = rec
                        risolti += 1
                        if risolti % 200 == 0:
                            # salvataggio intermedio: un run interrotto non perde l'anno in corso
                            salva_csv_anno(tipo_cod, anno, atti)
                            save_manifest(manifest)
                            print(f"  [{anno} {TIPI_ATTO[tipo_cod]}] risolti {risolti}/{len(tasks)}...", flush=True)
            if risolti < len(tasks):
                completo = False
            salva_csv_anno(tipo_cod, anno, atti)
            save_manifest(manifest)
            print(f"  [{anno} {TIPI_ATTO[tipo_cod]}] atti: {len(righe)} | risolti ora: {risolti}/{len(tasks)}", flush=True)

    print(f"{'Completato' if completo else 'Incompleto'}.", flush=True)
    esito_file = os.environ.get("SCRAPER_ESITO")
    if esito_file:
        with open(esito_file, "w", encoding="utf-8") as f:
            f.write("completo" if completo else "incompleto")


if __name__ == "__main__":
    main()
