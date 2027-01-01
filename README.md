# static-feeds

Feed Atom statici e pipeline di aggiornamento per FreshRSS, pubblicati via GitHub Pages.

## Feed archivi (statici, completi)

- `tank-archive.atom`: archivio completo di Tank Encyclopedia, 1589 voci con date di pubblicazione vere.
- `naval-aviation-archive.atom`: articoli di Naval Aviation non coperti dal feed vivo, 22 voci.

## Pipeline aggiornamenti (GitHub Actions, ogni 6 ore)

`generate_updates.py` interroga la REST API WordPress di tanks-encyclopedia.com, naval-encyclopedia.com e plane-encyclopedia.com e produce:

- `updates-tanks.atom`, `updates-naval.atom`, `updates-plane.atom`: solo le modifiche vere ad articoli vecchi. Le voci non hanno `<published>`, solo `<updated>` con la data di modifica, e GUID giornaliero `tag:dominio,upd:post-{id}-{data}`, così i lettori le mostrano come nuove senza duplicare l'articolo originale. Filtri anti-rumore: correzioni entro 48 ore dalla pubblicazione ignorate, modifiche senza variazioni di testo o immagini ignorate (confronto hash), eventi di massa oltre 15 modifiche assorbiti senza emissione.
- `live-tanks.atom`: ultimi 20 articoli di Tank Encyclopedia con date vere, per i lettori il cui server non raggiunge la REST del sito (il feed nativo del sito è guasto e i bridge vedono solo la home).
- `updates-state.json`: stato della pipeline (data di modifica e hash per post). Un giro fallito non perde nulla: lo stato avanza solo insieme all'Atom rigenerato.

Il workflow `.github/workflows/updates.yml` esegue lo script ogni 6 ore e salva i risultati con un commit automatico. Su repository pubblico GitHub Actions e Pages sono gratuiti.

Per riusarla su altri siti WordPress: cambia i domini in `SITES` nello script e gli URL in `base_url`.
