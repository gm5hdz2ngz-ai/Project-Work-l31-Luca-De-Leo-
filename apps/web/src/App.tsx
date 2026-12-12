import {useEffect, useRef, useState, type FormEvent, type KeyboardEvent} from 'react';
import {ApiError, apiRequest} from './api/client';
import {readEvents} from './api/sse';
import {incompleteMessage} from './api/generation';
import logo from './assets/vena-helmet.png';

type Conversation = {id: string; title: string};
type Message = {id: string; role: string; content: string; status: string; generation_id?: string};
type Profile = {id:string; label:string; base_url:string; model:string; configured:boolean; has_key:boolean; thinking:boolean; max_output_tokens:number|null; effective_max_output_tokens:number; reasoning_effort:string|null};
type Configuration = {default:string; profiles:Profile[]};
type EventRecord = {id:number; kind:string; payload:Record<string,unknown>};
type Run = {id:string; created_at:string; status:string; prompt_tokens:number|null; completion_tokens:number|null};
type Confirmation = {id:string; generation_id:string; conversation_id:string; tool:string; arguments:Record<string,unknown>};

// Riusa gli errori del client VENA senza mostrare HTML o risposte arbitrarie di provider esterni.
function errorMessage(error:unknown) {
  if (error instanceof ApiError && error.body && typeof error.body === 'object' && 'detail' in error.body) {
    const detail = (error.body as {detail:unknown}).detail;
    if (typeof detail === 'string') return detail;
  }
  return error instanceof Error ? error.message : 'Errore imprevisto.';
}

// La chat coordina soltanto presentazione e decisioni dell'utente: il ciclo agentico resta nel backend.
export function App() {
  const [conversations,setConversations]=useState<Conversation[]>([]);
  const [selected,setSelected]=useState<string|null>(null);
  const [messages,setMessages]=useState<Message[]>([]);
  const [profiles,setProfiles]=useState<Profile[]>([]);
  const [profile,setProfile]=useState('local');
  const [input,setInput]=useState('');
  const [busy,setBusy]=useState(false);
  const [status,setStatus]=useState('Pronta');
  const [error,setError]=useState('');
  const [events,setEvents]=useState<EventRecord[]>([]);
  const [pending,setPending]=useState<Confirmation|null>(null);
  const [settingsOpen,setSettingsOpen]=useState(false);
  const [endpoint,setEndpoint]=useState('');
  const [model,setModel]=useState('');
  const [key,setKey]=useState('');
  const [clearKey,setClearKey]=useState(false);
  const [thinking,setThinking]=useState(false);
  const [outputLimit,setOutputLimit]=useState('');
  const [reasoningEffort,setReasoningEffort]=useState('');
  const [configStatus,setConfigStatus]=useState('');
  const [configBusy,setConfigBusy]=useState(false);
  const [deleting,setDeleting]=useState<string|null>(null);
  const [runs,setRuns]=useState<Run[]>([]);
  const [selectedRun,setSelectedRun]=useState('');
  const sending=useRef(false);
  const controller=useRef<AbortController|null>(null);
  const bottom=useRef<HTMLDivElement>(null);
  const sequence=useRef(0);
  const displayedRun=runs.find(run=>run.id===selectedRun);
  // Il totale usa i consumi misurati dell'esecuzione selezionata, mai la lunghezza del testo.
  const totalTokens=displayedRun?.prompt_tokens!=null&&displayedRun.completion_tokens!=null
    ? displayedRun.prompt_tokens+displayedRun.completion_tokens : null;
  const chosen=profiles.find(p=>p.id===profile);

  // Carica cronologia e configurazione locale, senza invocare il modello all'apertura.
  useEffect(()=>{
    let active=true;
    Promise.all([apiRequest<Conversation[]>('/conversations'),apiRequest<Configuration>('/profiles')])
      .then(([chats,config])=>{if(active){setConversations(chats);setProfiles(config.profiles);setProfile(config.default);}})
      .catch(e=>{if(active)setError(errorMessage(e));});
    return ()=>{active=false;};
  },[]);

  // Cambiare preset aggiorna il modulo senza recuperare la chiave salvata dal server.
  useEffect(()=>{
    setEndpoint(chosen?.base_url??'');setModel(chosen?.model??'');setKey('');setClearKey(false);
    setThinking(chosen?.thinking??false);
    setOutputLimit(chosen?.max_output_tokens==null?'':String(chosen.max_output_tokens));
    setReasoningEffort(chosen?.reasoning_effort??'');
  },[chosen]);

  // Scorre soltanto il contenitore dei messaggi, senza spostare l'intera pagina.
  useEffect(()=>{bottom.current?.scrollIntoView({block:'nearest'});},[messages]);

  // Recupera dal database la chat e l'eventuale conferma rimasta pendente.
  async function loadChat(id:string) {
    const version=++sequence.current;
    setSelected(id);setError('');setEvents([]);setStatus('Caricamento');setPending(null);
    try {
      const [saved,proposal,history]=await Promise.all([apiRequest<Message[]>(`/conversations/${id}/messages`),
        apiRequest<Confirmation|null>(`/conversations/${id}/pending`),apiRequest<Run[]>(`/conversations/${id}/runs`)]);
      if(version!==sequence.current)return;
      setMessages(saved);setPending(proposal);setRuns(history);setStatus(proposal?'Conferma richiesta':'Pronta');
      const runId=proposal?.generation_id??history[0]?.id;setSelectedRun(runId??'');
      if(runId){const rows=await apiRequest<EventRecord[]>(`/runs/${runId}/events`);if(version===sequence.current)setEvents(rows);}
    } catch(e){if(version===sequence.current)setError(errorMessage(e));}
  }

  // Apre una chat vuota senza cancellare conversazioni o proposte presenti nelle altre chat.
  function newChat(){++sequence.current;setSelected(null);setMessages([]);setPending(null);setEvents([]);setRuns([]);setSelectedRun('');setError('');setStatus('Pronta');}

  // Elimina la chat scelta dopo conferma, senza annullare prenotazioni aziendali già registrate.
  async function removeChat(chat:Conversation){
    if(busy||deleting)return;
    if(!window.confirm(`Eliminare “${chat.title}” e i relativi log? Le proposte in attesa saranno annullate. Le prenotazioni già registrate resteranno nel database.`))return;
    setDeleting(chat.id);setError('');
    try{
      await apiRequest(`/conversations/${chat.id}`,{method:'DELETE'});
      if(selected===chat.id)newChat();
      setConversations(await apiRequest<Conversation[]>('/conversations'));
    }catch(e){setError(errorMessage(e));}finally{setDeleting(null);}
  }

  // Seleziona una traccia storica senza cambiare la conversazione o alterare i suoi eventi.
  async function selectRun(id:string){
    const version=++sequence.current;setSelectedRun(id);
    try{const rows=await apiRequest<EventRecord[]>(`/runs/${id}/events`);
      if(version===sequence.current)setEvents(rows);
    }catch(e){if(version===sequence.current)setError(errorMessage(e));}
  }

  // Invio spedisce il prompt; Maiusc+Invio aggiunge una riga. La composizione IME non invia messaggi.
  function composerKey(event:KeyboardEvent<HTMLTextAreaElement>){
    if(event.key!=='Enter'||event.shiftKey||event.nativeEvent.isComposing||event.keyCode===229)return;
    event.preventDefault();
    if(event.repeat||event.ctrlKey||event.altKey||event.metaKey||sending.current||busy||deleting||pending||!chosen?.configured)return;
    event.currentTarget.form?.requestSubmit();
  }

  // Consuma token, eventi e conferme dello stesso flusso; infine rilegge lo stato persistito.
  async function execute(path:string,body:unknown,id:string) {
    setBusy(true);setError('');setStatus('Connessione al modello');
    const abort=new AbortController();controller.current=abort;
    let runId:string|null=null;
    setMessages(previous=>[...previous.filter(m=>m.id!=='stream'),{id:'stream',role:'assistant',content:'',status:'running'}]);
    try {
      const response=await fetch('/api'+path,{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(body),signal:abort.signal});
      if(!response.ok)throw new ApiError(response.status,await response.json());
      if(!response.body)throw new Error('Stream assente.');
      await readEvents(response.body,data=>{
        if(typeof data.generation_id==='string')runId=data.generation_id;
        if(data.type==='generation_started')setStatus('Elaborazione della richiesta');
        if(data.type==='token'&&typeof data.text==='string')setMessages(old=>old.map(m=>m.id==='stream'?{...m,content:m.content+data.text}:m));
        if(data.type==='event'){
          const record=data.event as EventRecord;
          setEvents(old=>[...old.filter(e=>e.id!==record.id),record]);
          if(record.kind==='tool_validated')setStatus('Consultazione: '+String(record.payload.tool).replaceAll('_',' '));
          if(record.kind==='model_request')setStatus('Preparazione della risposta');
        }
        if(data.type==='confirmation')setPending({...data,conversation_id:id} as unknown as Confirmation);
        if(data.type==='done'){
          setStatus(data.status==='waiting_confirmation'?'Conferma richiesta':data.status==='completed'?'Completata':'Risposta incompleta');
          if(data.status==='incomplete')setError(incompleteMessage(data.finish_reason));
        }
        if(data.type==='error'){setStatus('Errore');setError(String(data.message));}
      });
    } catch(e){setStatus(abort.signal.aborted?'Interrotta':'Errore');if(!abort.signal.aborted)setError(errorMessage(e));}
    finally {
      controller.current=null;
      try {
        const [saved,proposal,chats,history]=await Promise.all([apiRequest<Message[]>(`/conversations/${id}/messages`),
          apiRequest<Confirmation|null>(`/conversations/${id}/pending`),apiRequest<Conversation[]>('/conversations'),
          apiRequest<Run[]>(`/conversations/${id}/runs`)]);
        setMessages(saved);setPending(proposal);setConversations(chats);setRuns(history);setSelectedRun(runId??history[0]?.id??'');
        if(runId)setEvents(await apiRequest<EventRecord[]>(`/runs/${runId}/events`));
      } catch(e){setError(errorMessage(e));}
      sending.current=false;setBusy(false);
    }
  }

  // Invia una richiesta naturale al modello selezionato; nessuna risposta fissa o fallback nascosto.
  async function submit(event:FormEvent){
    event.preventDefault();const text=input.trim();if(!text||sending.current||busy||deleting||pending||!chosen?.configured)return;
    sending.current=true;
    setBusy(true);setEvents([]);
    try{
      let id=selected;
      if(!id){id=(await apiRequest<Conversation>('/conversations',{method:'POST'})).id;setSelected(id);}
      setMessages(old=>[...old,{id:'user-new',role:'user',content:text,status:'running'}]);setInput('');
      await execute('/chat/stream',{conversation_id:id,message:text,profile},id);
    }catch(e){sending.current=false;setError(errorMessage(e));setBusy(false);}
  }

  // Invia solo identità della proposta e scelta: i parametri mostrati restano immutabili sul server.
  async function decide(approved:boolean){
    if(!pending||sending.current||busy||deleting)return;sending.current=true;const proposal=pending;setPending(null);
    await execute(`/runs/${proposal.generation_id}/confirmation`,{conversation_id:proposal.conversation_id,
      confirmation_id:proposal.id,approved},proposal.conversation_id);
  }

  // Salva le credenziali solo nel backend locale; non le registra nella cronologia o nel debug.
  async function saveSettings(event:FormEvent){
    event.preventDefault();setConfigBusy(true);setConfigStatus('');
    try{
      const result=await apiRequest<Configuration>(`/profiles/${profile}`,{method:'PUT',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({base_url:endpoint,model,api_key:key,clear_key:clearKey,thinking,make_default:true,
          max_output_tokens:outputLimit===''?null:Number(outputLimit),reasoning_effort:profile==='openrouter'?(reasoningEffort||null):null})});
      setProfiles(result.profiles);setKey('');setConfigStatus('Configurazione salvata.');
    }catch(e){setConfigStatus(errorMessage(e));}finally{setConfigBusy(false);}
  }

  // Il controllo usa /models: nessun consumo di token e nessuna installazione automatica di modelli.
  async function checkModel(){
    setConfigBusy(true);try{const result=await apiRequest<{message:string}>(`/profiles/${profile}/check`,{method:'POST'});
      setConfigStatus(result.message);}catch(e){setConfigStatus(errorMessage(e));}finally{setConfigBusy(false);}
  }

  return <div className="shell">
    <aside className="sidebar" aria-label="Cronologia conversazioni">
      <div className="brand"><img src={logo} alt=""/><div><strong>V.E.N.A.</strong><small>Assistente aziendale · L-31</small></div></div>
      <button className="new-chat" disabled={busy||!!deleting} onClick={newChat}>＋ Nuova conversazione</button>
      <nav>{conversations.map(chat=><div key={chat.id} className={`chat-row ${selected===chat.id?'selected':''}`}>
        <button className="chat-title" disabled={busy||!!deleting} onClick={()=>void loadChat(chat.id)}>{chat.title}</button>
        <button className="delete-chat" aria-label={`Elimina conversazione: ${chat.title}`} title="Elimina conversazione"
          disabled={busy||!!deleting} onClick={()=>void removeChat(chat)}>×</button>
      </div>)}</nav>
      <p className="aside-note">VIRTUAL ENGAGEMENT<br/>NEURAL ASSISTANT</p>
    </aside>
    <main>
      <header><div><h1>Assistente V.E.N.A.</h1><p>Catalogo e prenotazioni · dati sintetici</p></div>
        <div className="model-controls"><label className="profile">Modello<select aria-label="Modello" value={profile} disabled={busy||!!deleting||!!pending}
          onChange={e=>setProfile(e.target.value)}>{profiles.map(p=><option key={p.id} value={p.id}>{p.label}</option>)}</select></label>
          <button aria-label="Configura modello" disabled={busy||!!deleting||!!pending} onClick={()=>setSettingsOpen(v=>!v)}>Configura</button></div>
      </header>
      {settingsOpen&&<section className="configuration" aria-label="Configurazione modello">
        <h2>Collega il tuo modello</h2><p>Endpoint compatibile con Chat Completions e chiamate di strumenti. Le chiavi restano su questa installazione.</p>
        <form onSubmit={e=>void saveSettings(e)}>
          <label>Endpoint base (con /v1)<input aria-label="Endpoint base" value={endpoint} onChange={e=>setEndpoint(e.target.value)} required/></label>
          <label>Nome del modello<input aria-label="Nome del modello" value={model} onChange={e=>setModel(e.target.value)} required/></label>
          <label>Token massimi per risposta del modello<input aria-label="Token massimi per risposta del modello" type="number" min="1" max="8192" step="1"
            value={outputLimit} placeholder={String(chosen?.effective_max_output_tokens??1024)} onChange={e=>setOutputLimit(e.target.value)}/></label>
          <p>Il limite vale per ogni chiamata del profilo selezionato. Lascia vuoto per usare il valore generale; gli altri profili non cambiano.</p>
          {profile==='openrouter'&&<><label>Ragionamento OpenRouter<select aria-label="Ragionamento OpenRouter" value={reasoningEffort} onChange={e=>setReasoningEffort(e.target.value)}>
            <option value="">Predefinito del modello</option><option value="low">Ridotto</option><option value="medium">Medio</option><option value="high">Esteso</option>
          </select></label><p>Se il modello esaurisce l’output senza rispondere, prova 4096 token e ragionamento ridotto. Il supporto dipende dal modello scelto dal provider.</p></>}
          <label>Chiave API<input type="password" autoComplete="off" value={key} onChange={e=>setKey(e.target.value)} placeholder={chosen?.has_key?'Già salvata · lascia vuoto per conservarla':'Se richiesta dal provider'}/></label>
          {chosen?.has_key&&<label className="check"><input type="checkbox" checked={clearKey} onChange={e=>setClearKey(e.target.checked)}/>Rimuovi chiave salvata</label>}
          {['local','vena','tailscale'].includes(profile)&&<label className="check"><input type="checkbox" checked={thinking} onChange={e=>setThinking(e.target.checked)}/>Ragionamento esteso, se supportato</label>}
          <div><button disabled={configBusy}>Salva configurazione</button> <button type="button" disabled={configBusy} onClick={()=>void checkModel()}>Verifica collegamento salvato</button></div>
        </form>
        <p role="status">{configStatus}</p>
        {profile==='local'&&<p>Con Ollama: avvia il servizio ed esegui <code>ollama pull qwen3:4b</code>. Il modello usa RAM o GPU del computer che ospita Ollama.</p>}
        {['groq','openrouter','cloud'].includes(profile)&&<p>Il cloud riceve i messaggi inviati. Usa solo dati sintetici. I piani gratuiti richiedono un account e hanno quote variabili.
          {' '}<a href={profile==='groq'?'https://console.groq.com/keys':'https://openrouter.ai/settings/keys'} target="_blank" rel="noreferrer">Gestisci la tua chiave</a>.</p>}
        {['vena','tailscale'].includes(profile)&&<p>Inserisci l'endpoint privato raggiungibile dalla tua macchina o VPN. Non pubblicare indirizzi o credenziali nel repository.</p>}
      </section>}
      {!chosen?.configured&&<div className="notice">Configura il provider selezionato per iniziare. Nessun simulatore è attivo.</div>}
      <section className="messages" aria-label="Messaggi" aria-live="polite">
        {!messages.length&&<div className="welcome"><img src={logo} alt=""/><h2>Il catalogo, a portata di conversazione.</h2>
          <p>Cerca prodotti, verifica le disponibilità e prepara una prenotazione. Ogni scrittura richiede la tua conferma.</p>
          <div className="suggestions">{['Quali monitor sono disponibili?','Cerco un notebook per ufficio','Avete hub USB-C disponibili?'].map(q=><button key={q} onClick={()=>setInput(q)}>{q}</button>)}</div></div>}
        {messages.map(m=><article key={m.id} className={`message ${m.role}`}><span>{m.role==='user'?'Tu':'V.E.N.A.'}</span><p>{m.content||'…'}</p>
          {['failed','incomplete','interrupted'].includes(m.status)&&<small>Esecuzione non completata · {m.status}</small>}</article>)}<div ref={bottom}/>
      </section>
      <footer>
        {pending&&<section className="confirmation" aria-label="Conferma prenotazione"><strong>Confermi questa prenotazione?</strong>
          <dl><dt>Prodotto</dt><dd>{String(pending.arguments.sku)}</dd><dt>Quantità</dt><dd>{String(pending.arguments.quantita)}</dd>
            <dt>Riferimento</dt><dd>{String(pending.arguments.riferimento)}</dd></dl><p>La conferma aggiornerà le scorte del catalogo dimostrativo.</p>
          <button disabled={busy} onClick={()=>void decide(true)}>Conferma prenotazione</button>{' '}
          <button disabled={busy} onClick={()=>void decide(false)}>Annulla operazione</button></section>}
        <div role="status" className="status"><span className={busy?'dot busy':'dot'}/>{status}</div>
        {error&&<p role="alert" className="error">{error}</p>}
        <form onSubmit={e=>void submit(e)}><label className="sr-only" htmlFor="message-input">Messaggio</label>
          <textarea id="message-input" value={input} onChange={e=>setInput(e.target.value)} placeholder="Chiedi informazioni sul catalogo…" maxLength={8000} rows={2} onKeyDown={composerKey} aria-describedby="composer-hint" disabled={busy||!!deleting||!!pending}/>
          {busy?<button type="button" onClick={()=>controller.current?.abort()}>Interrompi</button>:<button disabled={!input.trim()||!!pending||!!deleting||!chosen?.configured}>Invia ↑</button>}</form>
        <p id="composer-hint" className="composer-hint">Invio per inviare · Maiusc+Invio per andare a capo</p>
        <details className="debug"><summary>Dettagli dell’esecuzione · {events.length} eventi
          {busy?' · conteggio token al termine':displayedRun?(totalTokens===null?' · token non disponibili':` · ${totalTokens} token`):''}</summary>
          <div className="debug-tools">
            {!!runs.length&&<label>Esecuzione <select aria-label="Esecuzione" value={selectedRun} disabled={busy||!!deleting}
              onChange={e=>void selectRun(e.target.value)}>{runs.map(run=><option key={run.id} value={run.id}>
                {new Date(run.created_at).toLocaleString('it-IT')} · {run.status}</option>)}</select></label>}
            {selected&&<a href={`/api/conversations/${selected}/export`} download>Scarica conversazione e log (JSON)</a>}
          </div>
          {displayedRun&&!busy&&<p>Token dell’esecuzione · input: {displayedRun.prompt_tokens??'non disponibili'} · output: {displayedRun.completion_tokens??'non disponibili'} · totale: {totalTokens??'non disponibile'}</p>}
          <div className="event-list">{events.map(e=><details key={e.id}><summary>{e.kind}{typeof e.payload.iteration==='number'?` · passo ${e.payload.iteration}`:''}</summary>
            <pre>{JSON.stringify(e.payload,null,2)}</pre></details>)}{!events.length&&<p>Gli eventi appariranno durante l'esecuzione.</p>}</div></details>
      </footer>
    </main>
  </div>;
}
