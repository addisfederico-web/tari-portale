# tari-portale-immobiliare

Atti degli "altri tributi" comunali (TARI, imposta di soggiorno, canone unico, ...) pubblicati dal Dipartimento delle Finanze (MEF), per comune e anno.

## Dati prodotti (`export_tari/<anno>/`)

Formato di tutti i CSV: UTF-8, separatore `;`.

- `link_delibere_tari_<anno>.csv`: una delibera per riga, con tributo, numero e date, e i link al documento (`url_documento`), alla variante AM e agli allegati (`url_allegato_at1`..`at3`, eventuali successivi in `altri_allegati`).
- `link_regolamenti_tari_<anno>.csv`: stessa struttura per i regolamenti.

`indici_tari_csv/` contiene gli indici scaricati dal MEF; `manifest_tari.json` tiene traccia degli atti già risolti.

## Aggiornamento (automatico)

Il workflow `Aggiorna TARI e altri tributi` gira ogni giorno da solo, controlla gli indici di tutti gli anni dal 2014 all'anno prossimo e aggiunge solo gli atti nuovi. Al massimo 300 minuti al giorno se la repo è pubblica, 50 se è privata (lo rileva da solo).
