import csv
import glob
import json
import os
import re
from collections import defaultdict
from typing import List, Dict, Any

ATTIS_DIR = "atti_tari"
MANIFEST_FILE = "manifest_tari.json"
EXPORT_DIR = "export_tari"

REGOLE_TRIBUTO = [
    ("tari", r"(?:\btari\b|rifiuti|utenze\s+domestic|utenze\s+non\s+domestic|tariff[ae]\s+rifiuti|parte\s+fissa|parte\s+variabile)"),
    ("imposta_soggiorno", r"(?:imposta\s+(?:di\s+)?soggiorno|contributo\s+soggiorno|strutture\s+ricettiv|alberghier|extralberghier|locazion[ei]\s+turistic)"),
    ("canone_unico", r"(?:canone\s+unico|816|160/2019|occupazione\s+(?:di\s+)?suolo|diffusione\s+(?:di\s+)?messaggi|pubblicitar)"),
]

VOCI_CHIAVE = [
    # TARI (tutte le utenze: residenti, non residenti, domestiche, non domestiche)
    ("tari_domestiche_residenti", r"(?:utenze\s+domestiche.*?(?:residenti|nuclei\s+familiari|componenti)|domestich[ei]\s+resident)"),
    ("tari_domestiche_non_residenti", r"(?:utenze\s+domestiche.*?(?:non\s+residenti|second[ae]\s+case|a\s+disposizione)|non\s+resident[ei].*?(?:domestich|utenze|tari|tariff))"),
    ("tari_domestiche_generiche", r"(?:utenze\s+domestiche|domestica|nuclei\s+familiari|componenti)"),
    ("tari_non_domestiche", r"(?:utenze\s+non\s+domestiche|non\s+domestica|attivit[àa]\s+commerciali|uffici|negozi|laboratori)"),
    ("tari_parte_fissa", r"(?:quota\s+fissa|parte\s+fissa|tariffa\s+fissa|ka|kb)"),
    ("tari_parte_variabile", r"(?:quota\s+variabile|parte\s+variabile|tariffa\s+variabile|kc|kd)"),
    # Imposta di soggiorno
    ("imposta_soggiorno_tariffa", r"(?:imposta\s+(?:di\s+)?soggiorno|contributo\s+soggiorno|alberghi|hotel|b&b|bed\s+and\s+breakfast|case\s+vacanza|locazioni\s+brevi|strutture\s+ricettive|a\s+persona\s+e\s+a\s+notte|per\s+notte)"),
    # Canone unico (art. 1, commi 816 e ss. L. n. 160/2019)
    ("canone_unico_816_l160_2019", r"(?:canone\s+unico|816|160/2019|occupazione\s+(?:di\s+)?suolo\s+pubblico|diffusione\s+(?:di\s+)?messaggi\s+pubblicitari|mq|m2)"),
]


def estrai_testo_pdf(pdf_path: str) -> tuple[str, str]:
    testo = ""
    try:
        import pypdf
        reader = pypdf.PdfReader(pdf_path)
        parti = [(page.extract_text() or "") for page in reader.pages]
        testo = "\n".join(parti).strip()
        if len(re.sub(r"\s+", "", testo)) >= 60:
            return testo, "testo_selezionabile_pypdf"
    except Exception:
        pass

    try:
        import pdfplumber
        parti = []
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                parti.append(page.extract_text() or "")
        testo = "\n".join(parti).strip()
        if len(re.sub(r"\s+", "", testo)) >= 60:
            return testo, "testo_selezionabile_pdfplumber"
    except Exception:
        pass

    try:
        from pdf2image import convert_from_path
        import pytesseract

        images = convert_from_path(pdf_path, dpi=250)
        ocr_parti = []
        for img in images:
            txt = pytesseract.image_to_string(img, lang="ita")
            if txt:
                ocr_parti.append(txt)
        testo_ocr = "\n".join(ocr_parti).strip()
        if testo_ocr:
            return testo_ocr, "ocr_tesseract"
    except Exception:
        pass

    return testo, "mancato_o_ocr_non_disponibile"


def normalizza_valore(valore_str: str) -> float | None:
    if not valore_str:
        return None
    s = valore_str.replace("€", "").replace("EUR", "").replace("%", "").strip().replace(" ", "")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        val = float(s)
        if 0.0 <= val <= 10000.0:
            return round(val, 4)
    except ValueError:
        return None
    return None


def rileva_tributo(testo: str, meta_tributo: str = "") -> str:
    if meta_tributo and meta_tributo in ("tari", "imposta_soggiorno", "canone_unico"):
        return meta_tributo
    punteggi = []
    for cod, pattern in REGOLE_TRIBUTO:
        matches = len(re.findall(pattern, testo, flags=re.IGNORECASE))
        if matches > 0:
            punteggi.append((matches, cod))
    if punteggi:
        punteggi.sort(reverse=True)
        return punteggi[0][1]
    return "tari"


def rileva_condizione_utenza(finestra: str) -> str:
    ha_non_res = bool(re.search(r"non\s+resident[ei]|second[ae]\s+case|a\s+disposizione", finestra, flags=re.IGNORECASE))
    ha_res = bool(re.search(r"\bresident[ei]\b|abitazione\s+principale|nucleo\s+familiare", finestra, flags=re.IGNORECASE))
    if ha_non_res and ha_res:
        return "residenti_e_non_residenti"
    if ha_non_res:
        return "non_residenti"
    if ha_res:
        return "residenti"
    return "tutte_le_utenze"


def estrai_aliquote_tari_soggiorno_canone(testo: str, tributo_atto: str, metodo_base: str) -> List[Dict[str, Any]]:
    risultati: List[Dict[str, Any]] = []
    righe = [re.sub(r"\s+", " ", r).strip() for r in testo.splitlines() if r.strip()]

    for i, riga in enumerate(righe):
        finestra = riga
        if i + 1 < len(righe) and len(riga) < 140:
            finestra = f"{riga} {righe[i + 1]}"

        if not re.search(
            r"(?:tari|tariff[ae]|utenze|domestich|non\s+domestich|resident|mq|m2|euro|€|quota\s+fissa|quota\s+variabile|soggiorno|canone\s+unico|816|160/2019|ricettiv|notte)",
            finestra,
            flags=re.IGNORECASE,
        ):
            continue

        numeri = re.findall(r"\b\d{1,4}(?:[.,]\d{1,4})\b", finestra)
        if not numeri:
            continue

        voce_cod = "altra_voce"
        for cod, pattern in VOCI_CHIAVE:
            if re.search(pattern, finestra, flags=re.IGNORECASE):
                voce_cod = cod
                break

        cond_utenza = rileva_condizione_utenza(finestra)
        if cond_utenza == "non_residenti" and voce_cod == "tari_domestiche_generiche":
            voce_cod = "tari_domestiche_non_residenti"
        elif cond_utenza == "residenti" and voce_cod == "tari_domestiche_generiche":
            voce_cod = "tari_domestiche_residenti"

        for n in numeri[:3]:
            val = normalizza_valore(n)
            if val is not None:
                risultati.append({
                    "tributo": tributo_atto,
                    "categoria_voce": voce_cod,
                    "condizione_utenza": cond_utenza,
                    "descrizione_riga": finestra[:220],
                    "valore": val,
                    "valore_raw": n,
                    "modalita_estrazione": metodo_base,
                })

    return risultati


def carica_metadata_manifest() -> Dict[str, Dict[str, Any]]:
    if not os.path.exists(MANIFEST_FILE):
        return {}
    with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("files", {})


def main():
    os.makedirs(EXPORT_DIR, exist_ok=True)
    manifest_files = carica_metadata_manifest()

    pdf_paths = sorted(glob.glob(os.path.join(ATTIS_DIR, "**", "*.pdf"), recursive=True))
    aliquote_per_anno: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    riepilogo_per_anno: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for pdf_path in pdf_paths:
        norm_path = os.path.normpath(pdf_path)
        parti = norm_path.split(os.sep)
        nome_file = parti[-1] if len(parti) >= 1 else ""
        anno = parti[-2] if len(parti) >= 2 else "sconosciuto"
        comune_cc = parti[-3] if len(parti) >= 3 else ""
        regione_cartella = parti[-4] if len(parti) >= 4 else ""

        cc = comune_cc.split("_")[-1] if "_" in comune_cc else ""
        comune = comune_cc.rsplit("_", 1)[0].replace("_", " ") if "_" in comune_cc else comune_cc
        regione = regione_cartella.replace("_", " ")

        file_id = f"{regione_cartella}/{comune_cc}/{anno}/{nome_file}"
        meta = manifest_files.get(file_id, {})
        if meta:
            cc = meta.get("codice_catastale") or cc
            comune = meta.get("comune") or comune
            regione = meta.get("regione") or regione
            anno = str(meta.get("anno") or anno)

        testo, metodo_testo = estrai_testo_pdf(pdf_path)
        tributo_atto = rileva_tributo(testo, meta.get("tributo", ""))

        if not testo.strip():
            riepilogo_per_anno[anno].append({
                "codice_catastale": cc,
                "comune": comune,
                "provincia": meta.get("provincia", ""),
                "regione": regione,
                "anno": anno,
                "tributo": tributo_atto,
                "numero_delibera": meta.get("numero_delibera", ""),
                "data_delibera": meta.get("data_delibera", ""),
                "file_pdf": nome_file,
                "stato_estrazione": "nessun_testo_estratto",
                "metodo": metodo_testo,
                "voci_trovate": 0,
            })
            continue

        estratte = estrai_aliquote_tari_soggiorno_canone(testo, tributo_atto, metodo_testo)
        stato = "ok" if estratte else "nessuna_voce_riconosciuta"

        riepilogo_per_anno[anno].append({
            "codice_catastale": cc,
            "comune": comune,
            "provincia": meta.get("provincia", ""),
            "regione": regione,
            "anno": anno,
            "tributo": tributo_atto,
            "numero_delibera": meta.get("numero_delibera", ""),
            "data_delibera": meta.get("data_delibera", ""),
            "file_pdf": nome_file,
            "stato_estrazione": stato,
            "metodo": metodo_testo,
            "voci_trovate": len(estratte),
        })

        for item in estratte:
            aliquote_per_anno[anno].append({
                "codice_catastale": cc,
                "comune": comune,
                "provincia": meta.get("provincia", ""),
                "regione": regione,
                "anno": anno,
                "tributo": item["tributo"],
                "numero_delibera": meta.get("numero_delibera", ""),
                "data_delibera": meta.get("data_delibera", ""),
                "file_pdf": nome_file,
                "categoria_voce": item["categoria_voce"],
                "condizione_utenza": item["condizione_utenza"],
                "descrizione_riga": item["descrizione_riga"],
                "valore": item["valore"],
                "valore_raw": item["valore_raw"],
                "modalita_estrazione": item["modalita_estrazione"],
            })

    cols_aliquote = [
        "codice_catastale",
        "comune",
        "provincia",
        "regione",
        "anno",
        "tributo",
        "numero_delibera",
        "data_delibera",
        "file_pdf",
        "categoria_voce",
        "condizione_utenza",
        "descrizione_riga",
        "valore",
        "valore_raw",
        "modalita_estrazione",
    ]
    cols_riep = [
        "codice_catastale",
        "comune",
        "provincia",
        "regione",
        "anno",
        "tributo",
        "numero_delibera",
        "data_delibera",
        "file_pdf",
        "stato_estrazione",
        "metodo",
        "voci_trovate",
    ]

    tutti_anni = sorted(set(aliquote_per_anno.keys()) | set(riepilogo_per_anno.keys()))
    for anno in tutti_anni:
        anno_dir = os.path.join(EXPORT_DIR, str(anno))
        os.makedirs(anno_dir, exist_ok=True)

        aliq_path = os.path.join(anno_dir, f"aliquote_tari_soggiorno_canone_{anno}.csv")
        with open(aliq_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols_aliquote)
            w.writeheader()
            w.writerows(aliquote_per_anno.get(anno, []))

        riep_path = os.path.join(anno_dir, f"riepilogo_tari_comuni_{anno}.csv")
        with open(riep_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols_riep)
            w.writeheader()
            w.writerows(riepilogo_per_anno.get(anno, []))

        print(
            f"[{anno}] {aliq_path} ({len(aliquote_per_anno.get(anno, []))} righe) | "
            f"{riep_path} ({len(riepilogo_per_anno.get(anno, []))} atti)",
            flush=True,
        )


if __name__ == "__main__":
    main()
