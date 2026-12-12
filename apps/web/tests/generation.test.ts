import test from 'node:test';
import assert from 'node:assert/strict';
import {incompleteMessage} from '../src/api/generation.ts';

// I diversi arresti mostrano cause diverse; nessuno dichiara che una scrittura sia annullata.
test('distingue length, filtro, errore e motivo sconosciuto',()=>{
  assert.match(incompleteMessage('length'),/singola chiamata/);
  assert.match(incompleteMessage('content_filter'),/filtro/);
  assert.match(incompleteMessage('error'),/errore/);
  for(const reason of ['content_filter','error','unknown',undefined]){
    assert.doesNotMatch(incompleteMessage(reason),/Limite di output/);
  }
  for(const reason of ['length','content_filter','error',null]){
    assert.doesNotMatch(incompleteMessage(reason),/prenotazione annullata|non.*salvat/i);
  }
});
