// The page's side of `worker.js`, which `PhononTTS` and `GraphonSTT` share: starting the worker,
// turning its replies into promises, caching the files it hands back, and failing what is
// pending when it dies or is disposed. Also the checks both `load`s make before a download.

import { storeBytes } from './fetch.js';

export class WorkerClient {
  #worker;
  #nextId = 0;
  /** Request id -> handlers for its replies, by message type. */
  #pending = new Map();
  #disposed = false;
  /** Why the client stopped, when it was not `dispose()`: the worker's crash. */
  #failure = null;
  #name;

  /**
   * @param {string | URL | undefined} workerUrl Where `worker.js` is, when a bundler did not
   *   pick it up from `new URL(..., import.meta.url)`.
   * @param {string} name The class using it, for error messages.
   */
  constructor(workerUrl, name) {
    this.#name = name;
    // `new URL(..., import.meta.url)` inline, not through a variable: it is the pattern Vite,
    // webpack 5, Parcel and esbuild recognise and rewrite when bundling the worker.
    const worker = workerUrl
      ? new Worker(workerUrl, { type: 'module' })
      : new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
    this.#worker = worker;
    worker.onmessage = ({ data }) => {
      // A file the worker downloaded, for the page to cache: see `storeBytes` for why.
      if (data.type === 'store') return void storeBytes(data.url, data.bytes);
      this.#pending.get(data.id)?.[data.type]?.(data);
    };
    worker.onerror = (e) => {
      e.preventDefault?.();
      // A dead worker never replies: fail what is pending and refuse what comes next, rather
      // than leaving later requests waiting forever.
      const error = new Error(`phonon-tts worker failed: ${e.message || 'could not start'}`);
      this.#disposed = true;
      this.#failure = error;
      worker.terminate();
      this.#failAll(error);
    };
  }

  get disposed() {
    return this.#disposed;
  }

  /** Why requests fail now: the worker's crash, or `dispose()`. */
  endError() {
    return this.#failure ?? new Error(`this ${this.#name} has been disposed`);
  }

  /** A new request id, for a request whose replies `listen` handles. */
  nextId() {
    return this.#nextId++;
  }

  /** Handle the replies to request `id`: `handlers[type](data)` for each. */
  listen(id, handlers) {
    this.#pending.set(id, handlers);
  }

  forget(id) {
    this.#pending.delete(id);
  }

  post(message, transfer = []) {
    this.#worker.postMessage(message, transfer);
  }

  /** Send `message` and resolve to its reply's value; `onProgress` gets its download progress. */
  request(message, { onProgress, transfer = [] } = {}) {
    if (this.#disposed) return Promise.reject(this.endError());
    const id = this.nextId();
    return new Promise((resolve, reject) => {
      this.listen(id, {
        progress: ({ file, loaded, total, cached }) => onProgress?.({ file, loaded, total, cached }),
        result: ({ value }) => {
          this.forget(id);
          resolve(value);
        },
        error: ({ message }) => {
          this.forget(id);
          reject(new Error(message));
        },
      });
      this.post({ ...message, id }, transfer);
    });
  }

  /** Stop the worker. Every pending request fails. */
  dispose() {
    if (this.#disposed) return;
    this.#disposed = true;
    this.#worker.terminate();
    this.#failAll(this.endError());
  }

  #failAll(error) {
    for (const handlers of this.#pending.values()) handlers.error({ message: error.message });
    this.#pending.clear();
  }
}

/** The `quant` and `threads` options, checked as both `load`s take them. */
export function checkQuantAndThreads(quant, threads) {
  if (quant !== 'f32' && quant !== 'q8') {
    throw new TypeError(`quant must be 'f32' or 'q8', got '${quant}'`);
  }
  if (threads !== 'auto' && !(Number.isInteger(threads) && threads >= 1)) {
    throw new TypeError(`threads must be 'auto' or a positive integer, got ${JSON.stringify(threads)}`);
  }
}

/** The options saying where the wasm modules are, made absolute for the worker. */
export function wasmUrls({ wasmUrl, threadsWasmUrl, simdWasmUrl, threadsSimdWasmUrl }) {
  const url = (u) => (u ? resolveUrl(u) : undefined);
  return {
    wasmUrl: url(wasmUrl),
    threadsWasmUrl: url(threadsWasmUrl),
    simdWasmUrl: url(simdWasmUrl),
    threadsSimdWasmUrl: url(threadsSimdWasmUrl),
  };
}

/** What `resolveUrl` takes: a URL string, relative to the page or absolute, or a `URL`. */
export function isUrl(url) {
  return typeof url === 'string' || url instanceof URL;
}

/**
 * An absolute URL for `url`. The worker resolves relative URLs against its own script, which
 * lives inside the package, so anything relative has to be made absolute against the page.
 */
export function resolveUrl(url) {
  return globalThis.location ? new URL(url, globalThis.location.href).href : String(url);
}
