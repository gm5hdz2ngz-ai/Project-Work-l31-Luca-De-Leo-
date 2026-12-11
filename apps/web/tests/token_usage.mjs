// Verifica il contatore con un modello reale: nessuna prenotazione o configurazione viene modificata.
import fs from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';
const library=process.env.PW_PLAYWRIGHT_MODULE?pathToFileURL(process.env.PW_PLAYWRIGHT_MODULE).href:'playwright-core';
const {chromium}=await import(library);
const base=process.env.PW_BASE_URL;
const output=process.env.PW_EVIDENCE_DIR;
if(!base||!output)throw new Error('Usare scripts/smoke_browser.py --tokens-only.');
const browser=await chromium.launch({headless:true,executablePath:process.env.PW_CHROMIUM_PATH,args:['--disable-gpu']});
const results=[];
try{
  for(const [name,viewport] of [['desktop',{width:1440,height:1000}],['mobile',{width:390,height:844}]]){
    const context=await browser.newContext({viewport});
    context.setDefaultTimeout(90000);
    // Il browser comunica solo con il backend locale del test; l'inferenza è invocata dal backend.
    await context.route('**/*',route=>new URL(route.request().url()).hostname==='127.0.0.1'?route.continue():route.abort());
    const page=await context.newPage();
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto(base);
    const created=page.waitForResponse(r=>r.url()===base+'/api/conversations'&&r.request().method()==='POST');
    const composer=page.getByRole('textbox',{name:'Messaggio'});
    let cid;
    for(const [index,prompt] of ['Ciao, presentati brevemente.','Quali monitor sono disponibili nel catalogo?'].entries()){
      await composer.fill(prompt);
      await composer.press('Enter');
      if(index===0)cid=(await (await created).json()).id;
      // Attende la persistenza e il refresh della UI, non soltanto l'evento SSE "done".
      await page.waitForFunction(count=>{
        const select=document.querySelector('.debug select');
        return select&&!select.disabled&&select.options.length===count;
      },index+1);
      // A pannello chiuso il select è nel DOM ma escluso dall'albero di accessibilità.
      const history=page.locator('.debug select');
      const selected=await history.inputValue();
      const exported=await (await context.request.get(base+`/api/conversations/${cid}/export`)).json();
      const run=exported.runs.find(r=>r.id===selected);
      assert.equal(run.status,'completed');
      const measures=exported.events.filter(e=>e.generation_id===selected&&e.kind==='model_result').map(e=>e.payload.usage);
      assert.ok(measures.length>0);
      for(const field of ['prompt_tokens','completion_tokens']){
        assert.ok(measures.every(m=>m&&Number.isInteger(m[field])),'Il provider non restituisce tutti i consumi');
        assert.equal(run[field],measures.reduce((sum,m)=>sum+m[field],0));
      }
      const total=run.prompt_tokens+run.completion_tokens;
      assert.equal(await page.locator('.debug').getAttribute('open'),null);
      assert.ok((await page.locator('.debug>summary').innerText()).includes(`${total} token`));
      await page.locator('.debug>summary').click();
      const detail=await page.locator('.debug>p').innerText();
      assert.ok(detail.includes(`input: ${run.prompt_tokens}`));
      assert.ok(detail.includes(`output: ${run.completion_tokens}`));
      assert.ok(detail.includes(`totale: ${total}`));
      await page.locator('.debug>summary').click();
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
      results.push({scenario:name,turn:index+1,status:'passed',llm_used:true,
        iterations:measures.length,prompt_tokens:run.prompt_tokens,completion_tokens:run.completion_tokens,total_tokens:total});
    }
    assert.deepEqual(errors,[]);
    await context.close();
  }
}finally{await browser.close();}
await fs.mkdir(output,{recursive:true});
await fs.writeFile(path.join(output,'token-results.json'),JSON.stringify(results,null,2));
console.log(JSON.stringify(results,null,2));
