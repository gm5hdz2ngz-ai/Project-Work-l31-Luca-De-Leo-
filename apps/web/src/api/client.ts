// Adattato da vena_webapp/src/api/client.ts: mantiene parsing degli errori e contratto tipizzato.
import { API_BASE_URL } from './config';

// Trasporta stato HTTP e corpo dell'errore fino alla chat, senza trasformare un errore in una risposta.
export class ApiError extends Error {
  status: number;
  body: unknown;
  // Conserva le informazioni restituite dal backend per mostrarne un messaggio comprensibile.
  constructor(status: number, body: unknown) {
    super(`API error ${status}`);
    this.status = status;
    this.body = body;
  }
}

// Accetta risposte JSON o testuali; un corpo vuoto è distinto da un JSON non valido.
async function parseResponse(response: Response) {
  const text = await response.text();
  if (!text) return null;
  try { return JSON.parse(text); } catch { return text; }
}

// Centralizza le richieste della UI al backend; nessuna chiave di provider è gestita dal browser.
export async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  const response = await fetch(`${API_BASE_URL}${path}`, {...options, headers});
  const body = await parseResponse(response);
  if (!response.ok) throw new ApiError(response.status, body);
  return body as T;
}
