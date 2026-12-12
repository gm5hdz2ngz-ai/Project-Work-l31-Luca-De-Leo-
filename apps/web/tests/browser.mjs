// Prove UI con il modello realmente configurato e il backend del PW su database isolato.
import fs from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';
const library=process.env.PW_PLAYWRIGHT_MODULE?pathToFileURL(process.env.PW_PLAYWRIGHT_MODULE).href:'playwright-core';
const {chromium}=await import(library);
const output=process.env.PW_EVIDENCE_DIR;
if(!output)throw new Error('Impostare PW_EVIDENCE_DIR.');
await fs.mkdir(output,{recursive:true});
const browser=await chromium.launch({headless:process.env.PW_HEADED!=='1',slowMo:process.env.PW_HEADED==='1'?250:0,executablePath:process.env.PW_CHROMIUM_PATH,args:['--disable-gpu']});
const results=[];
try{
  for(const [name,viewport] of [['desktop',{width:1440,height:1000}],['mobile',{width:390,height:844}]]){
    const context=await browser.newContext({viewport});
    context.setDefaultTimeout(180000);
    const failures=[];
    await context.route('**/*',route=>new URL(route.request().url()).hostname==='127.0.0.1'?route.continue():route.abort());
    const page=await context.newPage();page.on('pageerror',e=>failures.push(e.message));
    await page.goto(process.env.PW_BASE_URL);
    await page.getByRole('button',{name:'Configura modello'}).click();
    await page.getByRole('textbox',{name:'Endpoint base'}).waitFor();
    await page.getByRole('button',{name:'Configura modello'}).click();
    const composer=page.getByRole('textbox',{name:'Messaggio'});
    const before=(await (await context.request.get(process.env.PW_BASE_URL+'/api/conversations')).json()).length;
    await composer.fill('Prenota 1 unità MON-24.');
    await composer.press('Shift+Enter');
    await composer.pressSequentially(`Riferimento sintetico PROVA-${name.toUpperCase()}.`);
    assert.match(await composer.inputValue(),/\n/);
    await composer.dispatchEvent('keydown',{key:'Enter',code:'Enter',isComposing:true});
    await composer.dispatchEvent('keydown',{key:'Enter',code:'Enter',repeat:true});
    assert.equal((await (await context.request.get(process.env.PW_BASE_URL+'/api/conversations')).json()).length,before);
    await composer.press('Enter');
    await page.getByRole('button',{name:'Conferma prenotazione'}).waitFor();
    await page.reload();
    await page.locator('nav button').filter({hasText:'Prenota 1 unità MON-24'}).first().click();
    await page.getByRole('button',{name:'Conferma prenotazione'}).waitFor();
    await page.getByRole('button',{name:name==='desktop'?'Conferma prenotazione':'Annulla operazione'}).click();
    await page.locator('.status').filter({hasText:'Completata'}).waitFor();
    // Il messaggio finale arriva con il refresh successivo all'evento SSE: aspetta che finisca.
    await page.waitForFunction(()=>{
      const composer=document.querySelector('#message-input');
      return composer&&!composer.disabled;
    });
    assert.match(await page.locator('.message.assistant').last().innerText(),name==='desktop'?/PRE-/i:/annullata/i);
    await page.locator('.debug>summary').click();
    await page.getByText(/confirmation_decided/).waitFor();
    await page.locator('.debug>summary').click();
    await composer.fill('Quali tastiere sono disponibili?');
    await composer.press('Enter');
    await page.locator('.status').filter({hasText:'Completata'}).waitFor();
    // Il messaggio finale arriva con il refresh successivo all'evento SSE: aspetta che finisca.
    await page.waitForFunction(()=>{
      const composer=document.querySelector('#message-input');
      return composer&&!composer.disabled;
    });
    await page.locator('.debug>summary').click();
    const history=page.getByRole('combobox',{name:'Esecuzione'});
    // Il messaggio SSE di completamento precede il caricamento della cronologia nel browser.
    // Aspetta la seconda esecuzione persistita prima di leggerne le opzioni.
    await history.locator('option').nth(1).waitFor({state:'attached'});
    const options=await history.locator('option').evaluateAll(nodes=>nodes.map(n=>n.value));
    assert.equal(options.length,2);
    await history.selectOption(options[1]);
    await page.getByText(/confirmation_decided/).waitFor();
    const downloadPromise=page.waitForEvent('download');
    await page.getByRole('link',{name:'Scarica conversazione e log (JSON)'}).click();
    const download=await downloadPromise;
    const exported=JSON.parse(await fs.readFile(await download.path(),'utf8'));
    assert.equal(exported.runs.length,2);
    assert.ok(exported.events.some(e=>e.kind==='confirmation_decided'));
    assert.ok(!JSON.stringify(exported).includes('api_key'));
    // Confronta il contatore visibile con i consumi persistiti della traccia selezionata.
    const selectedRun=exported.runs.find(run=>run.id===options[1]);
    const expectedTokens=selectedRun.prompt_tokens!==null&&selectedRun.completion_tokens!==null
      ? `${selectedRun.prompt_tokens+selectedRun.completion_tokens} token` : 'token non disponibili';
    assert.ok((await page.locator('.debug>summary').innerText()).includes(expectedTokens));
    await page.locator('.debug>summary').click();
    assert.equal(await page.locator('.debug').getAttribute('open'),null);
    assert.ok((await page.locator('.debug>summary').innerText()).includes(expectedTokens));
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
    page.once('dialog',dialog=>dialog.dismiss());
    await page.getByRole('button',{name:/Elimina conversazione:/}).first().click();
    assert.equal(await page.locator('.chat-row').count(),1);
    page.once('dialog',dialog=>dialog.accept());
    await page.getByRole('button',{name:/Elimina conversazione:/}).first().click();
    await page.locator('.chat-row').waitFor({state:'hidden'});
    assert.equal(await page.locator('.message').count(),0);
    await page.reload();
    await page.getByRole('button',{name:'Configura modello'}).waitFor();
    assert.equal(await page.locator('.chat-row').count(),0);

    assert.deepEqual(failures,[]);
    results.push({scenario:name,status:'passed',llm_used:true,
      usage:exported.runs.map(run=>({prompt_tokens:run.prompt_tokens,completion_tokens:run.completion_tokens})),
      checks:['configurazione','proposta','refresh','conferma o rifiuto','risposta','debug','layout','JavaScript','Invio','Maiusc+Invio','composizione IME','esportazione log','conteggio token a pannello chiuso','esecuzioni precedenti','cancellazione persistente'],screenshots:false});
    await context.close();
  }
}finally{await browser.close();}
await fs.writeFile(path.join(output,'browser-results.json'),JSON.stringify(results,null,2));
console.log(JSON.stringify(results,null,2));
