// Acquisisce la UI e i log di una conversazione reale già eseguita; tutte le scritture HTTP sono bloccate.
import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
import {chromium} from 'playwright-core';

const [base, conversationId, prefix, executablePath] = process.argv.slice(2);
const browser = await chromium.launch({headless:true, executablePath});
try {
  const context = await browser.newContext({viewport:{width:1440,height:1050},locale:'it-IT'});
  await context.route('**/*', route => {
    const request = route.request();
    return new URL(request.url()).origin === base && request.method() === 'GET' ? route.continue() : route.abort();
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const chats = await (await context.request.get(base+'/api/conversations')).json();
  const chat = chats.find(row => row.id === conversationId);
  assert.ok(chat, 'Conversazione di prova assente');
  await page.goto(base);
  await page.locator('nav').getByRole('button',{name:chat.title,exact:true}).click();
  await page.locator('.message.assistant').last().waitFor();
  await page.locator('.status').filter({hasText:'Pronta'}).waitFor();
  await page.evaluate(() => document.fonts.ready);
  const response = await context.request.get(base+'/api/conversations/'+conversationId+'/export');
  assert.equal(response.status(),200);
  const exported = await response.json();
  assert.ok(exported.events.length > 0);
  assert.equal(await page.locator('.message').count(),exported.messages.length);
  await fs.writeFile(prefix+'.json',JSON.stringify(exported,null,2));
  await page.screenshot({path:prefix+'-chat.png',fullPage:true});
  await page.locator('.debug>summary').click();
  const result = page.locator('.event-list > details').filter({has:page.locator('summary').filter({hasText:'tool_result'})}).last();
  if(await result.count()) {
    await result.locator('summary').first().click();
    await result.locator('pre').scrollIntoViewIfNeeded();
  }
  await page.screenshot({path:prefix+'-debug.png',fullPage:true});
  assert.deepEqual(errors,[]);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),true);
  await context.close();
} finally {
  await browser.close();
}
