import csv
import datetime
import hashlib
import io
import json
import os
import re
import time
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import requests

HOST = "https://" + "www1.finanze.gov.it"
BASE_PATH = "/finanze2/dipartimentopolitichefiscali/fiscalitalocale/nuova_at/"
BASE_DIR_URL = HOST + BASE_PATH
CSV_ENDPOINT = BASE_DIR_URL + "dati/download_csv_nuova_at.php"
DOWNLOAD_LIB_URL = BASE_DIR_URL + "download_lib.php"
RISULTATO_URL = BASE_DIR_URL + "risultato.htm"

OUTPUT_DIR = "atti_tari"
INDICI_DIR = "indici_csv"
MANIFEST_FILE = "manifest_tari.json"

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


def clean_name(text: str) -> str:
    text = re.sub(r'[\\/*?:"<>|]', "_", text.strip())
    return re.sub(r"\s+", "_", text)


def load_manifest() -> dict:
    if os.path.exists(MANIFEST_FILE):
        with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("files", {})
        data.setdefault("csv_hashes", {})
        return data
    return {"files": {}, "csv_hashes": {}}


def save_manifest(manifest: dict):
    with open(MANIFEST_FILE, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


def _get_ci(row: dict, *candidates: str) -> str:
    """Ricerca case-insensitive tra le colonne della riga CSV."""
    lowered = {(k or "").strip().upper(): (v or "").strip() for k, v in row.items()}
    for cand in candidates:
        val = lowered.get(cand.upper(), "")
        if val:
            return val
    for k, v in lowered.items():
        if v and any(cand.upper() in k for cand in candidates):
            return v
    return ""


def is_tari_row(row: dict, tributo: str) -> bool:
    """Verifica se la riga riguarda TARI (inclusa TARI corrispettiva o riferimenti nei campi testuali)."""
    campi_da_controllare = [
        tributo,
        _get_ci(row, "NOTE", "OGGETTO", "DESCRIZIONE", "TIPO_ATTO", "TRIBUTO", "COD_TRIBUTO"),
    ]
    for col_name, val in row.items():
        if val and any(k in (col_name or "").upper() for k in ("TRIBUTO", "NOTE", "OGGETTO", "DESCRIZIONE", "ATTO")):
            campi_da_controllare.append(str(val))
    testo = " ".join(campi_da_controllare).upper()
    return bool(re.search(r"\bTARI\b", testo))


def recupera_url_con_key(
    anno: str, regione: str, pr: str, cc: str, nome_file: str, tributo: str = ""
) -> str:
    """Fallback: apre risultato.htm per il singolo comune se download_lib.php richiede ?key=..."""
    pagina_htm = MAPPA_PAGINA_REGIONE.get(regione.lower().strip(), "sceltaregione.htm")
    payload = {
        "anno": anno,
        "lista": "1",
        "r": "1",
        "pagina": pagina_htm,
        "cm": "",
        "pr": pr,
        "cc": cc,
        "DOWNLOAD": "Procedi",
    }
    if tributo:
        payload["tributo"] = tributo

    r = requests.post(RISULTATO_URL, data=payload, headers=HEADERS, timeout=30)
    r.raise_for_status()
    r.encoding = "latin-1"
    soup = BeautifulSoup(r.text, "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "download_lib.php" in href and nome_file in href:
            return urljoin(RISULTATO_URL, href)
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if nome_file.lower().endswith(".pdf") and nome_file.lower() in href.lower():
            return urljoin(RISULTATO_URL, href)
    return ""


def scarica_pdf(
    anno: str, regione: str, pr: str, cc: str, nome_file: str, tributo: str = ""
) -> bytes:
    # 1. Prova accesso diretto tramite ?nome=...
    r = requests.get(DOWNLOAD_LIB_URL, params={"nome": nome_file}, headers=HEADERS, timeout=45)
    if r.status_code == 200 and r.content.lstrip()[:4] == b"%PDF":
        return r.content

    # 2. Fallback tramite risultato.htm per recuperare l'eventuale ?key=...
    url_con_key = recupera_url_con_key(anno, regione, pr, cc, nome_file, tributo=tributo)
    if url_con_key:
        r2 = requests.get(url_con_key, headers=HEADERS, timeout=45)
        r2.raise_for_status()
        if r2.content.lstrip()[:4] == b"%PDF" or len(r2.content) > 500:
            return r2.content
    return b""


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(INDICI_DIR, exist_ok=True)

    manifest = load_manifest()
    files_db = manifest.setdefault("files", {})
    csv_hashes = manifest.setdefault("csv_hashes", {})

    anno_corrente = datetime.date.today().year
    anni = [str(y) for y in range(anno_corrente + 1, 2014, -1)]
    tipi = [("D", "delibere"), ("R", "regolamenti")]

    nuovi_pdf = 0

    for anno in anni:
        for tipo_cod, tipo_nome in tipi:
            csv_key = f"{anno}_{tipo_cod}"
            print(f"Scarico indice CSV TARI/AT {anno} ({tipo_nome})...", flush=True)

            try:
                r_csv = requests.get(
                    CSV_ENDPOINT,
                    params={"tipo": tipo_cod, "anno": anno},
                    headers=HEADERS,
                    timeout=90,
                )
                r_csv.raise_for_status()
            except Exception as e:
                print(f"  Indice non disponibile per {anno} ({tipo_nome}): {e}", flush=True)
                continue

            raw_bytes = r_csv.content
            header_preview = raw_bytes[:1000].upper()
            if len(raw_bytes) < 50 or (
                b"CODICE_CATASTALE" not in header_preview
                and b"COMUNE" not in header_preview
                and b";" not in raw_bytes[:1000]
            ):
                print(f"  Nessun dato valido nel CSV {anno} ({tipo_nome})", flush=True)
                continue

            nuovo_csv_hash = hashlib.sha256(raw_bytes).hexdigest()
            if csv_hashes.get(csv_key) == nuovo_csv_hash:
                print(f"  [INVARIATO] CSV {anno} ({tipo_nome}) già aggiornato.", flush=True)
                continue

            # Salva la copia aggiornata dell'indice CSV nella repo
            csv_path = os.path.join(INDICI_DIR, f"at_{tipo_nome}_{anno}.csv")
            with open(csv_path, "wb") as f:
                f.write(raw_bytes)

            testo = raw_bytes.decode("latin-1", errors="replace")
            reader = csv.DictReader(io.StringIO(testo), delimiter=";")

            scaricati_in_questo_csv = 0
            for row in reader:
                cc = _get_ci(row, "CODICE_CATASTALE", "COD_CATASTALE", "CODICE CATASTALE")
                comune = _get_ci(row, "COMUNE", "DENOMINAZIONE_COMUNE", "DEN_COM")
                pr = _get_ci(row, "PR", "PROVINCIA", "SIGLA_PROVINCIA")
                regione = _get_ci(row, "REGIONE", "DENOMINAZIONE_REGIONE", "DEN_REG")
                tributo = _get_ci(
                    row, "TRIBUTO", "COD_TRIBUTO", "DESCRIZIONE_TRIBUTO", "TIPO_TRIBUTO"
                )
                if not regione or not is_tari_row(row, tributo):
                    continue

                nomi_file = []
                for col_name, val in row.items():
                    if (
                        col_name
                        and any(k in col_name.upper() for k in ("FILE", "PDF", "ATTO", "DOC"))
                        and val
                    ):
                        for part in re.split(r"[,;\s]+", val):
                            fn = part.strip().strip('"').strip("'")
                            if fn.lower().endswith(".pdf"):
                                nomi_file.append(fn)

                for nome_file in nomi_file:
                    reg_clean = clean_name(regione.title())
                    com_clean = clean_name(comune)
                    file_id = f"{reg_clean}/{com_clean}_{cc}/{anno}/{nome_file}"

                    if file_id in files_db:
                        continue

                    try:
                        contenuto = scarica_pdf(
                            anno, regione, pr, cc, nome_file, tributo=tributo
                        )
                    except Exception as e:
                        print(f"    Errore download {nome_file}: {e}", flush=True)
                        continue

                    if not contenuto:
                        continue

                    rel_path = os.path.join(
                        OUTPUT_DIR, reg_clean, f"{com_clean}_{cc}", anno, nome_file
                    )
                    os.makedirs(os.path.dirname(rel_path), exist_ok=True)
                    with open(rel_path, "wb") as f:
                        f.write(contenuto)

                    files_db[file_id] = {
                        "tipo": tipo_nome,
                        "tributo": tributo or "TARI",
                        "regione": regione,
                        "provincia": pr,
                        "comune": comune,
                        "codice_catastale": cc,
                        "numero_delibera": _get_ci(row, "NUMERO", "N_DELIBERA", "NUM_ATTO"),
                        "data_delibera": _get_ci(row, "DATA_DELIBERA", "DATA_ATTO", "DATA"),
                        "data_pubblicazione": _get_ci(row, "DATA_PUBBLICAZIONE", "DATA_PUBB"),
                        "note": _get_ci(row, "NOTE", "OGGETTO", "DESCRIZIONE"),
                        "anno": anno,
                        "sha256": hashlib.sha256(contenuto).hexdigest(),
                        "bytes": len(contenuto),
                    }
                    nuovi_pdf += 1
                    scaricati_in_questo_csv += 1

                    if scaricati_in_questo_csv % 100 == 0:
                        print(
                            f"    Scaricati {scaricati_in_questo_csv} PDF TARI per {anno} ({tipo_nome})...",
                            flush=True,
                        )
                        save_manifest(manifest)

                    time.sleep(0.02)

            csv_hashes[csv_key] = nuovo_csv_hash
            save_manifest(manifest)
            print(f"  Completato {anno} ({tipo_nome}): +{scaricati_in_questo_csv} nuovi PDF TARI.", flush=True)

    print(f"\nTutto completato! Nuovi PDF TARI scaricati oggi: {nuovi_pdf}", flush=True)


if __name__ == "__main__":
    main()
