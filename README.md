# Zanella Record

Tool di raccolta SVO2 per una ZED X One su ZED Box Mini. Registra segmenti temporanei durante la fascia configurata e conserva quelli vicini ad attività nella zona di lavoro. Non etichetta le azioni. La posa YOLO è attiva dalla prima acquisizione; se il modello non funziona, il registratore conserva tutti i segmenti e mostra l'errore.

## Preparazione della Box

1. Copiare questa cartella sulla Box. La diagnosi del 3 dicembre 2026 ha confermato JetPack 6.2.1/L4T 36.4.7, Python 3.10, ZED SDK 5.0.7, `CameraOne` e la camera. `probe-camera` e `inspect-probes` hanno confermato 4K/15 fps e la leggibilità dei due SVO2; hanno anche misurato i gap descritti sotto. Il registratore aggiornato rinvia la rotazione durante l'attività rilevata. PyTorch 2.8.0 e Torchvision 0.23.0 sono stati installati sulla Box con successo. Per una nuova installazione, creare la venv e installare i wheel Jetson per CUDA 12.6:

   ```bash
   python3 -m venv --system-site-packages .venv
   .venv/bin/python -m pip install --only-binary=:all: --index-url https://pypi.jetson-ai-lab.io/jp6/cu126/+simple/ 'torch==2.8.0' 'torchvision==0.23.0'
   .venv/bin/python -c 'import torch, torchvision; print(torch.__version__, torchvision.__version__, torch.version.cuda, torch.cuda.is_available())'
   ```

   La coppia 2.8/0.23 è nella [matrice ufficiale Torchvision](https://github.com/pytorch/vision#installation). Il repository di wheel è [Jetson AI Lab](https://pypi.jetson-ai-lab.io/); per una versione diversa di JetPack/CUDA, verificare prima la compatibilità. La [guida Ultralytics per Jetson](https://docs.ultralytics.com/guides/nvidia-jetson/) avverte che i wheel PyTorch generici di PyPI possono non essere adatti alla piattaforma.

2. Eseguire `bash scripts/install_box.sh`. Lo script usa il codice da questa cartella, installa NumPy 1.26.4 e Ultralytics nella venv mantenendo i wheel Jetson già presenti di PyTorch e Torchvision, verifica lo scambio NumPy/PyTorch e CUDA, scarica `yolo11n-pose.pt` e crea due servizi `systemd`. Richiede rete per i pacchetti e il modello, e `sudo` per i servizi. Se la verifica fallisce, si ferma prima di modificare i servizi. Sulla Box il backend ha prima rifiutato l'installazione editable e poi ha prodotto un wheel `UNKNOWN-0.0.0` con l'installazione standard: per questo lo script non costruisce più il pacchetto locale.
3. Aprire `http://<IP_BOX>:8080/` dalla rete privata e controllare il poligono iniziale sul frame. La ROI copre forno, pressa e passaggio dell'operatore a destra, secondo i PNG forniti. Correggerla dopo aver visto un ciclo reale. Se il frame non appare, verificare il servizio camera e l'orario.

Su un'installazione precedente, `data/config.json` viene preservato. Per applicare esplicitamente la nuova ROI e il profilo 4K/15 fps senza cambiare orari, rete e margini, usare `python3 -m zanella_record apply-scene --data-dir ./data` dalla cartella del progetto, poi riavviare il registratore. Il comando sostituisce un'eventuale ROI già calibrata: farne una copia prima, se serve conservarla.

La pagina non ha password applicativa e ascolta su tutte le interfacce. Limitare l'accesso con rete privata/firewall o modificare `web_host` in `data/config.json` a `127.0.0.1` per usarla via tunnel. Dopo una modifica a `web_host` o `web_port` riavviare `zanella-web`; gli altri parametri vengono riletti dal registratore entro 5 secondi, salvo modello YOLO e FPS che richiedono riavvio/riapertura come indicato nello stato.

## Comandi utili

```bash
python3 -m zanella_record diagnose --data-dir ./data
python3 -m zanella_record apply-scene --data-dir ./data
python3 -m zanella_record probe-camera --data-dir ./data --seconds 10
python3 -m zanella_record inspect-probes --data-dir ./data
sudo systemctl status zanella-record zanella-web
sudo journalctl -u zanella-record -f
```

`probe-camera` va eseguito con il registratore fermo e quando la postazione non lavora: apre la camera, produce due SVO2 da 10 secondi in `data/probes/` e stampa risoluzione reale, fps e gap di timestamp, distinguendo gli intervalli interni da quello fra i file. `inspect-probes` rilegge i due SVO2 più recenti e confronta frame dichiarati/letti e timestamp salvati; non richiede la camera libera. Se il servizio è già installato, usare `sudo systemctl stop zanella-record`, eseguire la prova di registrazione e poi `sudo systemctl start zanella-record`. I file di prova non vengono cancellati automaticamente.

`data/record.log` e `data/web.log` sono log persistenti a rotazione. `data/clips/` contiene le clip da copiare sul PC. `data/temporary/` contiene i segmenti in corso e i file interrotti da verificare manualmente. Non cancellare `data/catalog.sqlite3` mentre i servizi sono attivi. La pagina permette solo di eliminare clip già finalizzate; nessun endpoint scarica SVO2.

## Criterio di salvataggio

- Fascia iniziale 06:30–18:30, ora Europe/Rome; acquisizione `HD4K` 3840×2160 a 15 fps e segmenti H.265 SVO2 di almeno 120 secondi. Il 4K della ZED X One supporta 15 fps; la risoluzione automatica può scegliere una modalità più bassa. [Modalità video Stereolabs](https://docs.stereolabs.com/docs/development/zed-sdk/modules/camera/frame-rate-and-latency).
- Analisi a circa 4 fps dentro la ROI iniziale ricavata dai PNG (`view_oven_1.png`, `view_oven.png`). Movimento rispetto a sfondo e frame precedente, oppure persona/posa YOLO nella ROI, attivano la conservazione. Soglia movimento iniziale 0,003, soglia pixel 18, confidenza posa 0,25: parametri prudenti da verificare su un ciclo reale. Il movimento non è mai annullato dalla posa.
- Ogni attivazione conserva i segmenti che intersecano i 120 secondi precedenti e i 180 successivi. Un segmento chiuso è promosso o scartato solo dopo che non può più ricadere nel margine iniziale di un'attivazione futura.
- La prova reale del 3 dicembre 2026 ha mostrato 200 ms di gap all'inizio di ogni SVO2 e 333 ms fra due SVO2; entrambi contengono i 150 frame acquisiti. Per questo la rotazione dopo 120 s viene rimandata finché movimento o posa indicano attività e per i 180 s successivi. Rimane possibile un gap se un'azione inizia proprio durante una rotazione inattiva o dopo un'assenza dell'operatore più lunga del margine. Verificare su un ciclo completo prima dell'uso operativo.
- Il primo avvio continuativo sulla Box ha mostrato gap periodici di 133 ms, con cadenza compatibile con l'analisi a 4 fps: il recupero dell'immagine 4K è una causa probabile. Ora lo SDK fornisce un'anteprima 640×360 direttamente con `retrieve_image(..., resolution=...)`; lo SVO resta in 4K. Misurare nuovamente i gap dopo il riavvio: l'efficacia di questa correzione richiede conferma sull'hardware.
- Dopo la modifica, la prima osservazione ha mostrato cinque gap da 133 ms in circa 12 secondi e nessuno nei 12 secondi successivi; restano da misurare periodi più lunghi. La pagina cancella l'avviso `frame_gap` dopo 10 secondi senza nuovi gap, mentre il log conserva gli eventi.
- Se la ROI non è impostata o YOLO non è disponibile, salva tutto nella fascia per evitare falsi negativi silenziosi. Sotto 5 GB liberi interrompe e finalizza la registrazione; riprende solo quando torna spazio libero. Le clip salvate non vengono mai eliminate automaticamente.
- Dopo un'interruzione elettrica i file temporanei in scrittura vengono marcati `interrupted` e lasciati sul disco. Vanno controllati manualmente. I file SVO2 chiusi sono riconciliati alla ripartenza.

I parametri sono in `data/config.json` e possono essere modificati tramite API `PUT /api/config` con JSON completo; la pagina espone zona e orari. `motion_threshold`, margini e durata segmenti sono valori iniziali da calibrare su un video campione. La pagina mostra stato, ultimi errori, clip e log. Il registratore non crea un video unico dell'intera giornata.

## Verifica hardware obbligatoria prima dell'uso operativo

Sul dispositivo reale registrare un ciclo completo, un'assenza dell'operatore e un periodo inattivo. Riprodurre ogni SVO2 e controllare i frame nei punti di rotazione; la pagina segnala un `frame_gap` se il timestamp mostra un intervallo anomalo. Verificare spazio necessario, carico/temperatura, ROI e sensibilità. Simulare disconnessione camera, riavvio e disco quasi pieno. L'ambiente di sviluppo non dispone di ZED X One, ZED SDK o GPU Jetson: queste verifiche non possono essere concluse qui.

## Sviluppo e test

`python3 -m pytest -q` esegue i test con camera e posa simulate. `python3 -m zanella_record web --data-dir /tmp/zanella-test` avvia la pagina senza camera per provare l'interfaccia.
