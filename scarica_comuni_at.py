def scarica_allegati_at(
    anno: str,
    regione: str,
    pr: str,
    cc: str,
    nome_file_principale: str,
    tributo: str = "",
    max_allegati: int = 10,
) -> list[tuple[str, bytes]]:
    if not nome_file_principale.lower().endswith(".pdf"):
        return []

    base_nome = nome_file_principale[:-4]
    trovati: list[tuple[str, bytes]] = []

    for idx in range(1, max_allegati + 1):
        nome_allegato = f"{base_nome}-at{idx}.pdf"
        try:
            contenuto = scarica_pdf(
                anno, regione, pr, cc, nome_allegato, tributo=tributo
            )
        except Exception:
            break

        # Verifica che sia un vero PDF e non una risposta HTML di errore
        if not contenuto or b"%PDF" not in contenuto[:1024]:
            break

        trovati.append((nome_allegato, contenuto))
        time.sleep(0.02)

    return trovati
