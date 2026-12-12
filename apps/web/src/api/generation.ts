// Traduce il motivo effettivo di arresto senza confondere budget, filtri e quota del provider.
export function incompleteMessage(reason:unknown):string {
  if(reason==='length')return 'Limite di output della singola chiamata raggiunto: risposta incompleta. Controlla il budget del profilo e i risultati degli strumenti prima di riprovare.';
  if(reason==='content_filter')return 'Risposta interrotta dal filtro del provider. Controlla i risultati degli strumenti prima di riprovare.';
  if(reason==='error')return 'Il provider ha interrotto la generazione con un errore. Controlla i dettagli e i risultati degli strumenti prima di riprovare.';
  return 'Il provider ha terminato la risposta senza completarla. Consulta il motivo nei dettagli dell’esecuzione.';
}
