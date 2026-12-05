import csv
import datetime
import hashlib
import io
import json
import os
import re
import time
from urllib.parse import urljoin, urlencode
from bs4 import BeautifulSoup
import requests

HOST = "https://www1.finanze.gov.it"
BASE_PATH = "/finanze2/dipartimentopolitichefiscali/fiscalitalocale/nuova_at/"
BASE_DIR_URL = HOST + BASE_PATH
CSV_ENDPOINT = BASE_DIR_URL + "dati/download_csv_nuova_at.php"
DOWNLOAD_LIB_URL = BASE_DIR_URL + "download_lib.php"
RISULTATO_URL = BASE_DIR_URL + "risultato.htm"

OUTPUT_ATTI_DIR = "atti_tari"
INDICI_DIR = "indici_tari_csv"
EXPORT_DIR = "export_tari"
MANIFEST_FILE = "manifest_tari.json"
SAVE_EVERY_N_PDFS = 10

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

TRIBUTI_TARGET = [
    ("tari", r"(?:\btari\b|rifiuti|utenze\s+domestic|utenze\s+non\s+domestic|tariff[ae]\s+rifiuti)"),
    ("imposta_soggiorno", r"(?:imposta\s+(?:di\s+)?soggiorno|contributo\s+soggiorno|strutture\s+ricettiv)"),
    ("canone_unico", r"(?:canone\s+unico|816|160/2019|occupazione\s+suolo|diffusione\s+messaggi)"),
]


def clean_name(text: str) -> str:
    text = re.sub(r'[\\/*?:"<>|]', "_", (text or "").strip())
    return re.sub(r"\s+", "_", text)


def _get_ci(row: dict, *candidates: str) -> str:
    lowered = {(k or "").strip().upper(): (v or "").strip() for k, v in row.items()}
    for cand in candidates:
        val = lowered.get(cand.upper(), "")
        if val:
            return val
    for k, v in lowered.items():
        if v and any(cand.upper() in k for cand in candidates):
            return v
    return ""


def classifica_tributo_riga(row: dict) -> str:
    testo_riga = " ".join(f"{k or ''} {v or ''}" for k, v in row.items())
    for cod, pattern in TRIBUTI_TARGET:
        if re.search(pattern, testo_riga, flags=re.IGNORECASE):
            return cod
    return "altro_atto_tari"


def estrai_nomi_pdf(row: dict) -> list[str]:
    nomi = []
    for col_name, val in row.items():
        if col_name and any(k in col_name.upper() for k in ("FILE", "PDF", "ATTO", "DOC", "LINK", "URL", "ALL", "AT1", "AT2")) and val:
            for part in re.split(r"[,;\s]+", val):
                fn = part.strip().strip('"').strip("'")
                if fn.lower().endswith(".pdf") or fn.startswith("http"):
                    if fn not in nomi:
                        nomi.append(fn)
    return nomi


def load_manifest() -> dict:
    if os.path.exists(MANIFEST_FILE):
        with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("files", {})
        data.setdefault("csv_hashes", {})
        data.setdefault("regolamenti_links", {})
        return data
    return {"files": {}, "csv_hashes": {}, "regolamenti_links": {}}


def save_manifest(manifest: dict):
    with open(MANIFEST_FILE, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


def recupera_url_con_key(
    session: requests.Session, anno: str, regione: str, pr: str, cc: str, nome_file: str, tipo_cod: str = "D"
) -> str:
    pagina_htm = MAPPA_PAGINA_REGIONE.get((regione or "").lower().strip(), "sceltaregione.htm")
    payload = {
        "anno": anno,
        "lista": "1",
        "r": "1",
        "pagina": pagina_htm,
        "cm": "",
        "pr": pr,
        "cc": cc,
        "tipo": tipo_cod,
        "DOWNLOAD": "Procedi",
    }
    try:
        r = session.post(RISULTATO_URL, data=payload, headers=HEADERS, timeout=20)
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
    except Exception:
        pass
    return ""


def costruisci_url_documento(
    session: requests.Session, anno: str, regione: str, pr: str, cc: str, nome_o_url: str, tipo_cod: str
) -> str:
    if nome_o_url.startswith("http"):
        return nome_o_url
    url_risolta = recupera_url_con_key(session, anno, regione, pr, cc, nome_o_url, tipo_cod=tipo_cod)
    if url_risolta:
        return url_risolta
    return f"{DOWNLOAD_LIB_URL}?{urlencode({'nome': nome_o_url})}"


def verifica_varianti_allegati_tari(
    session: requests.Session, anno: str, regione: str, pr: str, cc: str, nome_file: str, tipo_cod: str = "R"
) -> dict[str, str]:
    """Verifica varianti AM.pdf e allegati comuni (-AT1.pdf, -AT2.pdf)."""
    trovati: dict[str, str] = {}
    if not nome_file.lower().endswith(".pdf"):
        return trovati
    base = nome_file[:-4]
    candidati = []
    if not base.lower().endswith("am"):
        candidati.append(("am", f"{base}AM.pdf"))
    for suffix in ("-AT1.pdf", "-AT2.pdf", "_AT1.pdf", "_AT2.pdf", "AT1.pdf", "AT2.pdf"):
        if not base.lower().endswith(suffix[:-4].lower()):
            candidati.append((suffix.strip("-_").replace(".pdf", "").lower(), f"{base}{suffix}"))

    for etichetta, nome_var in candidati:
        url_key = recupera_url_con_key(session, anno, regione, pr, cc, nome_var, tipo_cod=tipo_cod)
        if url_key:
            trovati[etichetta] = url_key
            continue
        url_dir = f"{DOWNLOAD_LIB_URL}?{urlencode({'nome': nome_var})}"
        try:
            resp = session.head(url_dir, headers=HEADERS, timeout=10, allow_redirects=True)
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if resp.status_code == 200 and ("pdf" in ctype or "octet-stream" in ctype):
                trovati[etichetta] = url_dir
        except Exception:
            pass
    return trovati


def scarica_pdf(
    session: requests.Session, anno: str, regione: str, pr: str, cc: str, nome_file: str, tipo_cod: str = "D"
) -> bytes:
    r = session.get(DOWNLOAD_LIB_URL, params={"nome": nome_file}, headers=HEADERS, timeout=30)
    if r.status_code == 200 and r.content.lstrip()[:4] == b"%PDF":
        return r.content

    url_con_key = recupera_url_con_key(session, anno, regione, pr, cc, nome_file, tipo_cod=tipo_cod)
    if url_con_key:
        r2 = session.get(url_con_key, headers=HEADERS, timeout=30)
        r2.raise_for_status()
        if r2.content.lstrip()[:4] == b"%PDF" or len(r2.content) > 500:
            return r2.content
    return b""


def salva_csv_regolamenti_tari_anno(anno: str, items: list[dict]):
    anno_dir = os.path.join(EXPORT_DIR, str(anno))
    os.makedirs(anno_dir, exist_ok=True)
    csv_path = os.path.join(anno_dir, f"link_regolamenti_tari_{anno}.csv")
    fieldnames = [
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
        "url_regolamento",
        "url_variante_am",
        "url_allegato_at1",
        "url_allegato_at2",
        "note",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for item in sorted(
            items,
            key=lambda x: (x.get("codice_catastale", ""), x.get("nome_file_principale", "")),
        ):
            writer.writerow({k: item.get(k, "") for k in fieldnames})


def main():
    os.makedirs(OUTPUT_ATTI_DIR, exist_ok=True)
    os.makedirs(INDICI_DIR, exist_ok=True)
    os.makedirs(EXPORT_DIR, exist_ok=True)

    manifest = load_manifest()
    files_db = manifest.setdefault("files", {})
    csv_hashes = manifest.setdefault("csv_hashes", {})
    regolamenti_links = manifest.setdefault("regolamenti_links", {})

    anno_corrente = datetime.date.today().year
    anni_env = os.environ.get("ANNI_TARI", "").strip()
    if anni_env:
        anni = [a.strip() for a in anni_env.split(",") if a.strip()]
    else:
        anni = [str(y) for y in range(anno_corrente + 1, 2013, -1)]

    nuove_delibere = 0
    nuovi_link_reg = 0

    with requests.Session() as session:
        for anno in anni:
            # 1. REGOLAMENTI (tipo=R): solo link in export_tari/<anno>/link_regolamenti_tari_<anno>.csv
            csv_key_r = f"{anno}_R"
            print(f"[TARI REGOLAMENTI - SOLO LINK] Indice CSV {anno}...", flush=True)
            try:
                r_csv_r = session.get(
                    CSV_ENDPOINT, params={"tipo": "R", "anno": anno}, headers=HEADERS, timeout=60
                )
                r_csv_r.raise_for_status()
                raw_r = r_csv_r.content
                if len(raw_r) >= 100 and b"CODICE_CATASTALE" in raw_r[:1000]:
                    hash_r = hashlib.sha256(raw_r).hexdigest()
                    csv_path_r = os.path.join(INDICI_DIR, f"tari_regolamenti_{anno}.csv")
                    with open(csv_path_r, "wb") as f:
                        f.write(raw_r)

                    testo_r = raw_r.decode("latin-1", errors="replace")
                    reader_r = csv.DictReader(io.StringIO(testo_r), delimiter=";")
                    for row in reader_r:
                        cc = _get_ci(row, "CODICE_CATASTALE", "COD_CATASTALE")
                        comune = _get_ci(row, "COMUNE", "DENOMINAZIONE_COMUNE")
                        pr = _get_ci(row, "PR", "PROVINCIA")
                        regione = _get_ci(row, "REGIONE", "DENOMINAZIONE_REGIONE")
                        if not regione and not cc:
                            continue

                        tributo_r = classifica_tributo_riga(row)
                        nomi_reg = estrai_nomi_pdf(row)
                        for fn in nomi_reg:
                            reg_key = f"{cc}_{anno}_{fn}"
                            if reg_key in regolamenti_links:
                                continue
                            url_reg = costruisci_url_documento(session, anno, regione, pr, cc, fn, tipo_cod="R")
                            varianti = verifica_varianti_allegati_tari(session, anno, regione, pr, cc, fn, tipo_cod="R")

                            regolamenti_links[reg_key] = {
                                "codice_catastale": cc,
                                "comune": comune,
                                "provincia": pr,
                                "regione": regione,
                                "anno": anno,
                                "tributo": tributo_r,
                                "numero_atto": _get_ci(row, "NUMERO", "N_DELIBERA", "NUM_ATTO"),
                                "data_atto": _get_ci(row, "DATA_DELIBERA", "DATA_ATTO", "DATA"),
                                "data_pubblicazione": _get_ci(row, "DATA_PUBBLICAZIONE", "DATA_PUBB"),
                                "nome_file_principale": fn,
                                "url_regolamento": url_reg,
                                "url_variante_am": varianti.get("am", ""),
                                "url_allegato_at1": varianti.get("at1", ""),
                                "url_allegato_at2": varianti.get("at2", ""),
                                "note": _get_ci(row, "NOTE", "OGGETTO", "DESCRIZIONE"),
                            }
                            nuovi_link_reg += 1
                            time.sleep(0.01)

                    csv_hashes[csv_key_r] = hash_r
                    items_anno = [v for v in regolamenti_links.values() if str(v.get("anno")) == anno]
                    salva_csv_regolamenti_tari_anno(anno, items_anno)
                    save_manifest(manifest)
            except Exception as e:
                print(f"  Indice regolamenti TARI non disponibile per {anno}: {e}", flush=True)

            # 2. DELIBERE / TARIFFE (tipo=D): scarica PDF per TARI, Imposta soggiorno, Canone unico
            csv_key_d = f"{anno}_D"
            print(f"[TARI DELIBERE - TARI / SOGGIORNO / CANONE UNICO] Indice CSV {anno}...", flush=True)
            try:
                r_csv_d = session.get(
                    CSV_ENDPOINT, params={"tipo": "D", "anno": anno}, headers=HEADERS, timeout=60
                )
                r_csv_d.raise_for_status()
            except Exception as e:
                print(f"  Indice delibere TARI non disponibile per {anno}: {e}", flush=True)
                continue

            raw_d = r_csv_d.content
            if len(raw_d) < 100 or b"CODICE_CATASTALE" not in raw_d[:1000]:
                print(f"  Nessun dato valido nel CSV delibere TARI {anno}", flush=True)
                continue

            nuovo_hash_d = hashlib.sha256(raw_d).hexdigest()
            if csv_hashes.get(csv_key_d) == nuovo_hash_d:
                print(f"  [INVARIATO] CSV delibere TARI {anno} già aggiornato.", flush=True)
                continue

            csv_path_d = os.path.join(INDICI_DIR, f"tari_delibere_{anno}.csv")
            with open(csv_path_d, "wb") as f:
                f.write(raw_d)

            testo_d = raw_d.decode("latin-1", errors="replace")
            reader_d = csv.DictReader(io.StringIO(testo_d), delimiter=";")
            scaricati_anno = 0

            for row in reader_d:
                cc = _get_ci(row, "CODICE_CATASTALE", "COD_CATASTALE")
                comune = _get_ci(row, "COMUNE", "DENOMINAZIONE_COMUNE")
                pr = _get_ci(row, "PR", "PROVINCIA")
                regione = _get_ci(row, "REGIONE", "DENOMINAZIONE_REGIONE")
                if not regione:
                    continue

                tributo_d = classifica_tributo_riga(row)
                nomi_file = estrai_nomi_pdf(row)
                for nome_file in nomi_file:
                    if nome_file.startswith("http"):
                        continue
                    reg_clean = clean_name(regione.title())
                    com_clean = clean_name(comune)
                    file_id = f"{reg_clean}/{com_clean}_{cc}/{anno}/{nome_file}"

                    if file_id in files_db:
                        if "tributo" not in files_db[file_id]:
                            files_db[file_id]["tributo"] = tributo_d
                        continue

                    try:
                        contenuto = scarica_pdf(session, anno, regione, pr, cc, nome_file, tipo_cod="D")
                    except Exception as e:
                        print(f"    Errore download {nome_file}: {e}", flush=True)
                        continue

                    if not contenuto:
                        continue

                    rel_path = os.path.join(
                        OUTPUT_ATTI_DIR, reg_clean, f"{com_clean}_{cc}", anno, nome_file
                    )
                    os.makedirs(os.path.dirname(rel_path), exist_ok=True)
                    with open(rel_path, "wb") as f:
                        f.write(contenuto)

                    files_db[file_id] = {
                        "tipo": "delibere_tari",
                        "tributo": tributo_d,
                        "regione": regione,
                        "provincia": pr,
                        "comune": comune,
                        "codice_catastale": cc,
                        "numero_delibera": _get_ci(row, "NUMERO", "N_DELIBERA", "NUM_ATTO"),
                        "data_delibera": _get_ci(row, "DATA_DELIBERA", "DATA_ATTO", "DATA"),
                        "data_pubblicazione": _get_ci(row, "DATA_PUBBLICAZIONE", "DATA_PUBB"),
                        "note": _get_ci(row, "NOTE", "OGGETTO", "DESCRIZIONE"),
                        "anno": anno,
                        "url_documento": costruisci_url_documento(session, anno, regione, pr, cc, nome_file, tipo_cod="D"),
                        "sha256": hashlib.sha256(contenuto).hexdigest(),
                        "bytes": len(contenuto),
                    }
                    nuove_delibere += 1
                    scaricati_anno += 1

                    if scaricati_anno % SAVE_EVERY_N_PDFS == 0:
                        print(f"    Scaricate {scaricati_anno} delibere TARI per {anno}...", flush=True)
                        save_manifest(manifest)

                    time.sleep(0.01)

            csv_hashes[csv_key_d] = nuovo_hash_d
            save_manifest(manifest)
            print(f"  Completato {anno} (delibere TARI): +{scaricati_anno} nuovi PDF.", flush=True)

    anni_reg = sorted({str(v.get("anno")) for v in regolamenti_links.values() if v.get("anno")})
    for a in anni_reg:
        salva_csv_regolamenti_tari_anno(a, [v for v in regolamenti_links.values() if str(v.get("anno")) == a])

    save_manifest(manifest)
    print(f"Completato TARI! Nuove delibere scaricate: {nuove_delibere} | Nuovi link regolamenti: {nuovi_link_reg}", flush=True)


if __name__ == "__main__":
    main()
