// Collaudo dei controlli reali su database isolato; solo le risposte LLM sono simulate, senza quote cloud.
import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
import {chromium} from 'playwright-core';
const base=process.env.PW_BASE_URL;
const output=process.env.PW_EVIDENCE_DIR;
if(!base||!output)throw new Error('Servono endpoint locale e cartella delle evidenze.');
const browser=await chromium.launch({headless:true,executablePath:process.env.PW_CHROMIUM_PATH,args:['--disable-gpu']});
const results=[];
try{
  for(const [name,viewport] of [['desktop',{width:1440,height:1000}],['mobile',{width:390,height:844}]]){
    const context=await browser.newContext({viewport});
    const page=await context.newPage();
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await context.route('**/*',route=>new URL(route.request().url()).hostname==='127.0.0.1'?route.continue():route.abort());
    await page.goto(base);
    await page.getByRole('combobox',{name:'Modello',exact:true}).selectOption('openrouter');
    await page.getByRole('button',{name:'Configura modello'}).click();
    const budget=page.getByRole('spinbutton',{name:'Token massimi per risposta del modello'});
    assert.equal(await budget.inputValue(),'4096');
    assert.equal(await page.getByRole('combobox',{name:'Ragionamento OpenRouter'}).inputValue(),'low');
    await budget.fill('4096');
    await page.getByRole('combobox',{name:'Ragionamento OpenRouter'}).selectOption('low');
    await page.getByLabel('Chiave API',{exact:true}).fill('synthetic-browser-key');
    await page.getByRole('button',{name:'Salva configurazione'}).click();
    await page.getByRole('status').filter({hasText:'Configurazione salvata.'}).waitFor();
    await page.reload();
    await page.getByRole('button',{name:'Configura modello'}).click();
    assert.equal(await budget.inputValue(),'4096');
    assert.equal(await page.getByRole('combobox',{name:'Ragionamento OpenRouter'}).inputValue(),'low');
    assert.equal(await page.getByLabel('Chiave API',{exact:true}).inputValue(),'');
    const cfg=await (await context.request.get(base+'/api/profiles')).json();
    assert.ok(!JSON.stringify(cfg).includes('synthetic-browser-key'));
    const local=cfg.profiles.find(p=>p.id==='local');
    assert.equal(local.effective_max_output_tokens,1024);
    await page.getByRole('combobox',{name:'Modello',exact:true}).selectOption('local');
    assert.equal(await budget.inputValue(),'');
    assert.equal(await page.getByRole('combobox',{name:'Ragionamento OpenRouter'}).count(),0);
    await page.getByRole('combobox',{name:'Modello',exact:true}).selectOption('openrouter');
    assert.equal(await budget.inputValue(),'4096');
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow orizzontale');
    await page.screenshot({path:path.join(output,`profiles-${name}.png`),fullPage:true});
    await page.getByRole('button',{name:'Configura modello'}).click();
    for(const [reason,expected] of [['length','singola chiamata'],['content_filter','filtro'],['error','errore']]){
      await page.route('**/api/chat/stream',route=>route.fulfill({status:200,contentType:'text/event-stream',body:
        'data: '+JSON.stringify({type:'done',status:'incomplete',finish_reason:reason})+'\n\n'}));
      await page.getByRole('textbox',{name:'Messaggio'}).fill('Prova UI '+reason);
      await page.getByRole('button',{name:'Invia ↑',exact:true}).click();
      await page.getByRole('alert').filter({hasText:expected}).waitFor();
      await page.waitForFunction(()=>!document.querySelector('#message-input').disabled);
      const message=await page.getByRole('alert').innerText();
      assert.ok(message.includes(expected));
      if(reason!=='length')assert.ok(!message.includes('Limite di output'));
      await page.unroute('**/api/chat/stream');
    }
    assert.deepEqual(errors,[]);
    results.push({viewport:name,status:'passed',llm_used:false,checks:['budget isolato','persistenza','chiave non esposta','reasoning solo OpenRouter','messaggi distinti','nessun overflow']});
    await context.close();
  }
}finally{
  await browser.close();
  await fs.writeFile(path.join(output,'profiles-results.json'),JSON.stringify(results,null,2));
}
console.log(JSON.stringify(results));
