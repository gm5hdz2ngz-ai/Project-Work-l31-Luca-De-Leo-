# Contratti del server MCP V.E.N.A.

Il client apre la sessione con `initialize`, chiede quali strumenti esistono con `tools/list` e li esegue con `tools/call`. La comunicazione usa stdio e l’SDK MCP ufficiale. Pydantic genera gli schemi JSON; l’harness controlla gli argomenti prima della chiamata e il risultato dopo.

Tutti i risultati hanno `ok: boolean`, `data` (dato tipizzato oppure null) ed `error` (messaggio oppure null). I guasti di trasporto o del processo sono distinti dagli errori aziendali.

| Tool | Input | Output `data` | Effetti |
| --- | --- | --- | --- |
| `cerca_prodotti` | `query`: stringa da 1 a 100 caratteri | Lista di prodotti, massimo 20 | Nessuna scrittura |
| `verifica_disponibilita` | `sku`: stringa da 1 a 40 caratteri | Prodotto corrente | Nessuna scrittura |
| `crea_prenotazione` | `sku`: 1–40 caratteri; `quantita`: intero 1–100; `riferimento`: 1–80 caratteri, sintetico | Prenotazione creata | Riduce le scorte e inserisce la prenotazione, in transazione |
| `consulta_prenotazione` | `codice`: stringa da 1 a 40 caratteri | Prenotazione esistente | Nessuna scrittura |

La ricerca combina le parole di `query`: ciascuna deve comparire nel nome, nello SKU o nella categoria. Per esempio `monitor 27 pollici` trova `Monitor IPS 27 pollici`. I caratteri `%` e `_` sono trattati come testo, non come filtri SQL.

Un prodotto contiene `sku`, `name`, `category` (stringhe), `price_cents` e `stock` (interi). Una prenotazione contiene `code`, `sku`, `reference`, `created_at` (stringhe) e `quantity` (intero). `created_at` conserva il timestamp UTC originale. Solo nel contesto inviato al modello, dopo la validazione MCP, vengono aggiunti `created_at_utc` con offset esplicito e `created_at_local` formattato per `Europe/Rome`; il contratto pubblico del tool rimane invariato. Gli schemi completi, inclusi `$defs` e tipi nullable, si ottengono da `tools/list`. Dopo la validazione del risultato MCP, l’harness aggiunge `price_eur` soltanto alla copia del prodotto inviata al modello: è una stringa calcolata esattamente da `price_cents`, senza modificare il risultato originale, lo schema MCP o il database.

Esempi di parametri:

```json
{"query":"monitor"}
{"sku":"MON-24"}
{"sku":"MON-24","quantita":2,"riferimento":"CLIENTE-DEMO"}
{"codice":"PRE-CODICE-RESTITUITO"}
```

Il modello propone `crea_prenotazione` quando la richiesta contiene i dati necessari. Questa proposta viene intercettata dall'harness e fa comparire la scheda di conferma: non esegue ancora la chiamata MCP. La descrizione inviata al modello esplicita questa distinzione, per evitare una domanda di conferma aggiuntiva in chat. Un «sì» testuale non autorizza la scrittura.

Per la scrittura il server richiede inoltre metadati MCP `authorization`, generati esclusivamente dall'harness dopo il clic dell'utente. Non fanno parte dei parametri selezionabili dal modello. L’autorizzazione vale solo per i parametri confermati e dura 120 secondi. Il suo identificativo è associato a una sola prenotazione. Una ripetizione della medesima chiamata autorizzata restituisce il risultato esistente senza ridurre nuovamente le scorte.

Errori previsti: prodotto o prenotazione inesistenti, scorte insufficienti, autorizzazione assente, diversa o scaduta. Un errore aziendale restituisce `ok=false` e non lascia modifiche parziali. Argomenti invalidi vengono respinti; tool inesistenti e guasti vengono registrati e restituiti al modello, entro i limiti del ciclo. Un timeout dopo una scrittura autorizzata viene trattato come esito incerto e non provoca un nuovo tentativo automatico.

Questo documento è una guida tecnica del software, non un capitolo dell'elaborato universitario.
