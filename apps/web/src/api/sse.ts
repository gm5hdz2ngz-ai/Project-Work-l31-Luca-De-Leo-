// Derivato dal parser SSE di vena_webapp/src/features/chat/chatApi.ts.
export type StreamEvent = {type: string; [key: string]: unknown};

// Un evento può arrivare in più pezzi. Conserviamo il testo fino alla lettura successiva.
export async function readEvents(body: ReadableStream<Uint8Array>, onEvent: (event: StreamEvent) => void) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let terminal = false;
  try {
    while (true) {
      const {value, done} = await reader.read();
      buffer += decoder.decode(value, {stream: !done});
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? '';
      for (const block of blocks) {
        const data = block.split(/\r?\n/).filter(line => line.startsWith('data:'))
          .map(line => line.slice(5).trimStart()).join('\n');
        if (!data) continue;
        const event = JSON.parse(data) as StreamEvent;
        if (!event || typeof event.type !== 'string') throw new Error('Evento del server non valido.');
        if (event.type === 'done' || event.type === 'error') terminal = true;
        onEvent(event);
      }
      if (done) break;
    }
    if (buffer.trim() || !terminal) throw new Error('Connessione interrotta: risposta non completata.');
  } finally {
    reader.releaseLock();
  }
}
