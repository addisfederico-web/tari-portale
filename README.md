# tari-portale-immobiliare

Atti degli "altri tributi" comunali (TARI, imposta di soggiorno, canone unico, ...) pubblicati dal Dipartimento delle Finanze (MEF), per comune e anno.

## Dati prodotti (`export_tari/<anno>/`)

Formato di tutti i CSV: UTF-8, separatore `;`.

- `link_delibere_tari_<anno>.csv`: una delibera per riga, con tributo, numero e date, e i link al documento (`url_documento`), alla variante AM e agli allegati (`url_allegato_at1`..`at3`, eventuali successivi in `altri_allegati`).
- `link_regolamenti_tari_<anno>.csv`: stessa struttura per i regolamenti.
- `tariffe_tari_<anno>.csv`: tariffe TARI lette dalle delibere (documento e allegati), una riga per voce:
  - `tipo_utenza`: `domestica` (con `componenti` = numero di componenti), `domestica_agevolata` (riduzioni: compostaggio, AIRE, ...), `domestica_pertinenza`, `domestica_non_residenti`, `non_domestica` (con `categoria_codice`).
  - `quota_fissa` in euro al m² (`unita_quota_fissa = euro_mq`); `quota_variabile` in euro l'anno per le utenze domestiche (`euro_anno`) e in euro al m² per le non domestiche (`euro_mq`).
  - I numeri usano il punto (`0.2726`); le colonne `_raw` hanno il valore come scritto nella delibera (`0,2726`).
  - `modalita_estrazione`: `tabella` (tabella del PDF), `testo` (righe di testo) o `ocr` (scansione), in ordine di affidabilità.
- `riepilogo_tariffe_tari_<anno>.csv`: una riga per delibera TARI elaborata, con link, esito e numero di tariffe trovate. `stato_estrazione`: `ok` (tariffe lette), `conferma_anno_precedente` (la delibera conferma tariffe già approvate: sono quelle dell'anno in `anno_tariffe_confermate`), `nessuna_tariffa_riconosciuta`. Un comune può avere più delibere TARI nello stesso anno (tariffe, scadenze, agevolazioni): solo alcune contengono le tariffe.

`indici_tari_csv/` contiene gli indici scaricati dal MEF; `manifest_tari.json` tiene traccia degli atti già risolti.

## Aggiornamento (automatico)

Il workflow `Aggiorna TARI e altri tributi` gira ogni giorno da solo, controlla gli indici di tutti gli anni dal 2014 all'anno prossimo, aggiunge solo gli atti nuovi e legge le tariffe delle delibere TARI non ancora elaborate. I PDF vengono scaricati, letti e subito eliminati: nella repo restano solo i CSV. Al massimo 300 minuti al giorno se la repo è pubblica, 50 se è privata (lo rileva da solo).
