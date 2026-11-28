# Schemi tecnici del Project Work

Per capire come sono collegate le parti del programma, apri questi diagrammi. I file `.puml` sono i sorgenti modificabili:

- `casi_uso.puml`: operatore, richieste e operazioni aziendali.
- `classi.puml`: harness, provider, client/server MCP e persistenza.
- `sequenza_prenotazione.puml`: chiamata a un tool di scrittura, sospensione e conferma, transazione, risposta.
- `database.puml`: entità, relazioni e vincoli dei due database SQLite integrati.

Le versioni PNG e SVG sono state renderizzate localmente con PlantUML 1.2026.10 e il layout Smetana. Le quattro figure sono inserite nella relazione. I sorgenti restano disponibili per modifiche; nessun diagramma è stato inviato a un servizio di rendering esterno.

Il requisito ufficiale non impone una particolare interfaccia grafica: richiede un harness agentico con interfaccia minima CLI o web. La chat React è la scelta di interfaccia di questa applicazione; l'oggetto del progetto è il sistema aziendale con server MCP e ciclo agentico proprio.
