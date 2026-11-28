import test from 'node:test';
import assert from 'node:assert/strict';
import {readEvents} from '../src/api/sse.ts';

// Costruisce una rete simulata che spezza anche i caratteri UTF-8 e le terminazioni CRLF.
function stream(text: string, size = 1) {
  const bytes = new TextEncoder().encode(text);
  return new ReadableStream<Uint8Array>({start(controller) {
    for(let i=0; i<bytes.length; i+=size) controller.enqueue(bytes.slice(i,i+size));
    controller.close();
  }});
}

test('UTF-8 e CRLF divisi tra pacchetti conservano testo ed eventi', async () => {
  const result: unknown[] = [];
  await readEvents(stream('data: {"type":"token","text":"È già così"}\r\n\r\ndata: {"type":"done"}\r\n\r\n'), e => result.push(e));
  assert.deepEqual(result,[{type:'token',text:'È già così'},{type:'done'}]);
});
test('chiusura prima del risultato finale segnala interruzione', async () => {
  await assert.rejects(readEvents(stream('data: {"type":"token","text":"Ciao"}\n\n'),()=>{}),/interrotta/);
});
test('evento JSON malformato viene segnalato', async () => {
  await assert.rejects(readEvents(stream('data: invalid\n\n'),()=>{}));
});
test('error è un evento terminale reale', async () => {
  const result: unknown[]=[];
  await readEvents(stream('data: {"type":"error","message":"Timeout"}\n\n'),e=>result.push(e));
  assert.equal(result.length,1);
});
