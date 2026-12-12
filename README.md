# V.E.N.A. — VIRTUAL ENGAGEMENT NEURAL ASSISTANT

Questa versione di V.E.N.A. è dedicata al Project Work L-31 (PW 26). Riprende alcuni componenti della piattaforma personale e li usa per gestire il catalogo e le prenotazioni di un negozio di informatica.

L'app usa un server MCP con quattro strumenti e un ciclo agentico che collega il modello al database. I dati sono dimostrativi e ogni prenotazione richiede una conferma prima di essere salvata.

## Installazione e avvio

Estrai lo ZIP e apri un terminale nella cartella `vena-pegaso`. Se hai già Docker, puoi partire dal primo metodo. Altrimenti usa gli script per Windows o Linux. Non devi creare il database a mano.

### Con Docker, su Windows o Linux

Su Windows serve Docker Desktop avviato e impostato per i container Linux. Su Linux servono Docker Engine e Compose. La versione di Compose deve essere almeno 2.24.

```bash
docker compose up -d --build
```

La prima volta il download e la compilazione possono richiedere qualche minuto. Quando termina, apri **http://localhost:8018**.

Per fermare l'app usa `docker compose stop`, per riaprirla `docker compose start`. Dopo aver aggiornato i sorgenti, ripeti il comando con `--build`. Per vedere eventuali errori: `docker compose logs --tail=100 app`.

I dati restano nel volume Docker. Non usare `docker compose down -v` se vuoi conservarli. L'app riparte con Docker al riavvio del computer, a meno che tu non l'abbia fermata con `stop`.

### Su Windows, senza Docker

Installa Python 3.11 o superiore e Node.js 22 LTS con npm. Poi:

1. Apri `installa_windows.cmd` e aspetta che finisca.
2. Apri `avvia_windows.cmd`.
3. Vai su **http://localhost:8016**.

Lascia aperta la finestra del server. Le volte successive basta `avvia_windows.cmd`; per fermarlo premi **Ctrl+C**.

### Su Linux, senza Docker

Servono Python 3.11 o superiore, il modulo `venv` e Node.js 22 LTS con npm.

```bash
python3 scripts/install.py
python3 scripts/run.py
```

Apri **http://localhost:8016**. Per gli avvii successivi basta il secondo comando; per fermare il server premi **Ctrl+C**. L'installazione prepara le dipendenze nella cartella del progetto: non serve copiarle da un altro computer.

## Scelta del modello

Il modello non è incluso. Dall'app apri **Configura**, scegli il profilo e inserisci l'indirizzo del servizio e il nome del modello. Aggiungi una chiave API solo se il servizio la richiede. Salva e premi **Verifica collegamento salvato**.

Puoi usare:

- **Ollama sul tuo computer.** Installa [Ollama](https://ollama.com/download), avvialo ed esegui `ollama pull qwen3:4b`. Nel profilo Locale indica `qwen3:4b` e l'endpoint `http://127.0.0.1:11434/v1`. Con Docker Desktop usa invece `http://host.docker.internal:11434/v1`.
- **Un provider cloud.** I profili Groq e OpenRouter hanno già l'indirizzo impostato. Servono una tua chiave e un modello che supporti gli strumenti. Controlla le quote del provider: l'accesso gratuito può avere limiti.
- **Un server compatibile OpenAI.** Inserisci il suo endpoint, terminante in `/v1`, e il nome esatto del modello. Se è remoto, deve essere raggiungibile dal computer o dal container che esegue l'app.

Il modello deve supportare streaming e tool calling. Con un modello remoto non serve una GPU sul computer dell'app. Con un provider cloud, anche il contenuto delle richieste viene inviato a quel servizio.

Su Docker Engine Linux un servizio locale in ascolto solo su `127.0.0.1` può non essere raggiungibile dal container. In quel caso serve un endpoint accessibile dalla rete Docker, oppure puoi usare l'avvio senza Docker.

### Configurazione provata con OpenRouter

Ho verificato il progetto sia con la mia inferenza privata VENA, raggiunta da Windows tramite tunnel SSH sulla VPN Tailscale, sia con un provider esterno. Il 12 dicembre 2026 ho aggiunto una prova manuale con OpenRouter, indipendente dal mio server. Per questa seconda prova ho usato questi valori nel profilo **OpenRouter**:

- Endpoint: `https://openrouter.ai/api/v1`
- Modello: `openrouter/free`
- Chiave API: la propria chiave OpenRouter, da inserire nell'app e non nel repository.

Dopo **Salva configurazione** e **Verifica collegamento salvato**, l'app ha indicato «Modello disponibile». Ho poi provato in una nuova conversazione: «Prenota una unità MON-24 con riferimento PROVA-OPENROUTER», confermando il funzionamento della prova.

Si tratta di una verifica manuale, distinta dai test automatici documentati sotto; non sono allegati log o screenshot di questa prova. Il solo controllo del catalogo non verifica il ciclo agentico. Con questo provider restano da documentare il conteggio dei token e il caso di conferma negata. Chi prova il progetto può usare questa configurazione con la propria chiave, nei limiti del servizio disponibili sul proprio account.

### Budget di generazione e risposte incomplete

In **Configura**, il campo **Token massimi per risposta del modello** vale soltanto per il profilo selezionato e per ogni chiamata del ciclo. Se lasciato vuoto usa `VENA_PW_MAX_OUTPUT_TOKENS`, inizialmente 1024 come nel collaudo descritto nella relazione. Non è il numero totale di token di una conversazione, né la quota gratuita residua.

Il preset OpenRouter parte da **4096** token e **Ragionamento OpenRouter → Ridotto**, entrambi modificabili. Questi valori vengono aggiunti anche ai profili precedenti che non avevano i nuovi campi, conservando endpoint e chiave. Le scelte già salvate nei nuovi campi restano invariate. Le variabili opzionali sono `VENA_PW_OPENROUTER_MAX_OUTPUT_TOKENS` e `VENA_PW_OPENROUTER_REASONING_EFFORT`. È un adattamento successivo alla prova cloud: il limite generale iniziale di 1024 e il collaudo riportato nella relazione non vengono riscritti. Il supporto al livello di ragionamento dipende dal modello effettivamente scelto dal provider. Queste impostazioni non cambiano la mia inferenza privata, Ollama o gli altri profili. Un limite più alto consente consumi maggiori e non garantisce che ogni richiesta si concluda.

Il debug distingue il limite di output dai filtri e dagli errori del provider. Nell’evento `model_result`, `provider_metadata` riporta il modello effettivo, l’identificativo della richiesta, il motivo nativo dell’arresto e il numero di token di ragionamento, quando comunicati dal provider. Il testo del ragionamento non viene registrato; i suoi token sono già compresi nell’output e non vengono aggiunti una seconda volta al totale.

Un’interruzione non ripete automaticamente chiamate o scritture. Se una prenotazione era già stata confermata, controlla il suo `tool_result` e il codice restituito prima di fare un altro tentativo. Il budget della proposta viene conservato anche nella ripresa dopo conferma.

Dopo un aggiornamento dei sorgenti, dalla stessa cartella del progetto esegui `docker compose up -d --build`: il volume esistente conserva configurazione e dati. Non usare `docker compose down -v`. Le nuove impostazioni si salvano dall’interfaccia, senza reinserire una chiave già presente.

### Collegamento tramite Tailscale, se necessario

Se il server ha un indirizzo Tailscale raggiungibile, puoi usarlo direttamente nell'endpoint. Se invece passi attraverso un altro computer della VPN, puoi aprire un tunnel SSH da PowerShell o dal terminale Linux:

```text
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18101:HOST_INFERENZA:8101 UTENTE@HOST_TAILSCALE
```

Sostituisci `HOST_INFERENZA` con il server del modello, `UTENTE` con l'utente SSH e `HOST_TAILSCALE` con il computer VPN che può raggiungerlo. `8101` è la porta dell'inferenza nell'esempio: cambiala se il servizio ne usa un'altra. Servono accesso SSH e inoltro TCP autorizzato.

Inserisci la password nel terminale, se richiesta, e lascia la finestra aperta. Nel profilo Tailscale usa:

- `http://127.0.0.1:18101/v1` con l'app senza Docker;
- `http://host.docker.internal:18101/v1` con Docker Desktop su Windows.

Su Docker Engine Linux resta la limitazione del loopback descritta sopra: usa un endpoint VPN raggiungibile dal container o avvia l'app senza Docker. Il tunnel va riaperto dopo aver chiuso il terminale; la password SSH non è la chiave API.

## Come provare la chat

Scrivi «Quali monitor sono disponibili?», poi «Prenota 2 unità MON-24 per CLIENTE-DEMO». L'app mostra la proposta: controlla i dati e scegli se confermare o annullare. Dopo la conferma puoi chiedere di consultare il codice della prenotazione.

**Invio** manda il messaggio, **Maiusc+Invio** va a capo. Dal pannello debug puoi leggere le operazioni eseguite e scaricare i log in JSON. Eliminare una conversazione cancella messaggi e log, ma conserva le prenotazioni già registrate.

## Dati e configurazione

Senza Docker i database SQLite si trovano in `.local`; con Docker sono nel volume `vena-data`. Le due installazioni conservano dati separati.

Gli orari delle prenotazioni restano salvati in UTC. Prima di passarli al modello, l’app prepara anche la data e l’ora in `Europe/Rome`, con CET/CEST e offset esplicito, gestendo ora solare e legale. La conversione riguarda sia la creazione sia la consultazione, comprese le prenotazioni già esistenti: non richiede modifiche al database. Il debug continua a mostrare gli orari degli eventi nel fuso del browser. La dipendenza `tzdata`, dichiarata nel progetto, fornisce i dati dei fusi anche quando il sistema non li include.

Puoi configurare tutto dalla pagina web oppure partire da `.env.example` per l'avvio normale e da `.env.docker.example` per Docker. Copia il file togliendo `.example` dal nome. Le impostazioni salvate dall'app hanno precedenza. Per cancellare una chiave già salvata usa la casella dedicata: lasciare il campo vuoto la conserva.

Se la porta è occupata, nell'avvio normale aggiungi `--port 8020` al comando di avvio. Con Docker imposta `VENA_PW_HTTP_PORT=8020` in `.env.docker` e usa:

```bash
docker compose --env-file .env.docker up -d --build
```

L'app è pensata per l'uso locale da parte di una persona e non ha un sistema di accesso multiutente. Non esporla direttamente su Internet. File `.env`, chiavi e database personali non vanno pubblicati.

## Dove trovare il codice e come eseguire i test

Il frontend è in `apps/web`, il backend in `apps/api/vena_pw`. Il ciclo agentico è in `harness.py`; `mcp_server.py` espone gli strumenti e `business.py` gestisce catalogo e prenotazioni. Le dipendenze sono dichiarate nei manifest e nei file lock del progetto.

Per installare anche gli strumenti di test usa `python3 scripts/install.py --dev` su Linux o `py -3 scripts/install.py --dev` su Windows. Poi, su Linux:

```bash
.venv/bin/python -m pytest -q --disable-socket --allow-unix-socket
npm --prefix apps/web test
.venv/bin/python scripts/check_repository.py
```

Su Windows sostituisci `.venv/bin/python` con `.venv\Scripts\python.exe`. I test usano database temporanei. Per il collaudo Docker c'è `scripts/check_docker.py`; per le prove con il modello configurato c'è `scripts/check_live.py`, che invia richieste reali e può consumare la quota del provider.

La prova `.venv/bin/python scripts/smoke_browser.py --profiles-only` controlla su desktop e mobile il salvataggio dei limiti separati e i messaggi di arresto, usando database temporanei e risposte LLM simulate, senza consumare quote cloud. Richiede la build del frontend e `PW_CHROMIUM_PATH`.

Per verificare soltanto il contatore nel browser con il modello configurato in `.env` o tramite variabili d’ambiente puoi eseguire `.venv/bin/python scripts/smoke_browser.py --tokens-only` (su Windows usa il percorso Python indicato sopra). Imposta `PW_CHROMIUM_PATH` al percorso del tuo Chrome o Chromium. La prova usa un database separato, richiede la build del frontend e invia richieste reali al modello: verifica input, output e totale su desktop e mobile confrontandoli con i log. Le evidenze locali vengono salvate in `.checks`, esclusa da Git.

Il collaudo originale comprende l’avvio Linux, il container Linux e undici scenari: sette con un modello reale e quattro con un provider controllato. Ho provato anche l'avvio Docker su Windows con il collegamento remoto. Restano da completare l'installazione Windows senza Docker e le prove con Ollama, Groq e gli altri provider cloud non verificati. La prova manuale con OpenRouter è descritta nella sezione dedicata sopra.

I dettagli sono nel [piano dei test](docs/PIANO_TEST.csv) e nella [matrice dei requisiti](docs/TRACCIABILITA.csv). Le evidenze selezionate, con log e screenshot, sono raccolte nell’[indice del collaudo](docs/evidenze/collaudo_2026-11-15/indice.html). I restanti dati temporanei in `.checks` restano esclusi dalla consegna.

Il totale dei token è visibile accanto a «Dettagli dell’esecuzione», anche a pannello chiuso. Aprendo il debug si trovano i token di input e output dell'intera esecuzione, sommando le chiamate al modello anche quando il ciclo si ferma per una conferma. I consumi dei singoli passaggi restano nei log. Se il provider non comunica un contatore in tutti i passaggi, quel dato resta «non disponibile»: non viene stimato dal testo. Il totale nei log, quando input e output sono presenti, è la loro somma; i frame cumulativi dello stream non vengono sommati tra loro. Se una chiamata si interrompe senza risultato, il consumo complessivo rimane sconosciuto.

Nel controllo aggiuntivo del 12 dicembre ho chiarito al modello che deve proporre la prenotazione prima del clic di conferma. Sono passati 75 test Python e il collaudo completo nel browser su desktop e mobile. La richiesta multiriga che aveva fatto emergere il problema è passata tre volte. Su dieci prove API, una ha ricevuto dall'inferenza soltanto «Prop» senza proporre il tool; le due ripetizioni successive sono passate. Ho conservato anche questo esito nei [risultati della verifica](docs/evidenze/collaudo_2026-12-12/risultati.json).

La correzione successiva alla prova OpenRouter separa i budget dei profili e prepara i prezzi in euro con calcoli interi prima di passarli al modello: 74900 centesimi diventano `749,00 €`. Il contratto MCP continua a restituire `price_cents`; il campo di presentazione `price_eur` riguarda solo la copia dei risultati nel contesto LLM. La conversione non dipende più dal calcolo del modello, ma la correttezza del testo generato va comunque verificata nelle prove con il provider scelto.

Sono passati 101 test Python, 5 test JavaScript e la build. La configurazione è stata verificata nel browser desktop e mobile con risposte controllate. Con l’inferenza privata, il notebook è stato riportato a 749,00 € e il seguito «ok prenotalo» ha richiesto i dati mancanti senza scrivere. I [risultati della correzione dei profili](docs/evidenze/collaudo_2026-12-12/provider_profiles.json) distinguono queste prove dalla verifica OpenRouter con la nuova configurazione, ancora da eseguire.

L’ulteriore [verifica degli orari](docs/evidenze/collaudo_2026-12-12/reservation_time.json) ha portato la suite a 116 test superati. Sono coperti i cambi dell’ora solare/legale, il passaggio di giorno e il funzionamento di `tzdata` senza database dei fusi del sistema. Con l’inferenza privata, una prenotazione delle 17:08:12 UTC è stata mostrata correttamente alle 18:08:12 CET. Nessun dato esistente è stato modificato.

Ho confrontato i due snippet a pagina 8 del PDF pronto per la consegna con i sorgenti: coincidono. La correzione riguarda le istruzioni al modello, mentre conferme, schemi MCP e transazioni restano quelli descritti nella relazione. I risultati del collaudo originale del 15 novembre restano distinti dalle prove successive.

Per approfondire: [strumenti MCP](docs/TOOLS_MCP.md), [diagrammi](docs/diagrammi/README.md) e [componenti riutilizzati](docs/PROVENIENZA.txt).

## Proprietà intellettuale

V.E.N.A. (Virtual Engagement Neural Assistant) è un progetto personale di Luca De Leo, avviato nel 2024. Questo repository contiene soltanto la versione universitaria del 2026.

Copyright © 2024–2026 Luca De Leo. Il codice e la documentazione sono distribuiti con licenza [MIT](LICENSE), concessa nel 2026, nei limiti dei diritti del titolare. Il nome, il logo e gli elementi grafici identificativi originali sono esclusi dalla licenza: consulta [BRAND.md](BRAND.md) per le condizioni. Le componenti di terze parti mantengono le rispettive licenze.
