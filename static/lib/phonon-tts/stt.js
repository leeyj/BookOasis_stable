// Speech to text in the browser: `GraphonSTT`, beside `PhononTTS`. The model runs in a worker
// of its own (`worker.js`, its `stt_` messages), so transcribing never blocks the page.

import { resolveHubModel } from './hub.js';
import { WorkerClient, checkQuantAndThreads, isUrl, resolveUrl, wasmUrls } from './client.js';

export class GraphonSTT {
  #client;

  /** The rate of the audio the model reads, in Hz. Sessions take any rate and resample it. */
  sampleRate;
  /** Seconds the words run behind the audio. */
  delay;
  /** The windows of the end-of-turn heads, in seconds; empty for a model without them. */
  inactivityWindows;
  /** CPU threads the model runs on, counting the worker that owns it. */
  threads;

  /**
   * Download (or read from cache) a Graphon or Graphlet export and start it in a worker.
   *
   * @param {import('./index.js').SpeechLoadOptions} options
   * @returns {Promise<GraphonSTT>}
   */
  static async load(options) {
    const { model, quant = 'q8', cache = true, onProgress, workerUrl, threads = 'auto' } = options ?? {};
    checkQuantAndThreads(quant, threads);
    if (model === undefined) {
      throw new TypeError("model is required: a SpeechModelSpec, or a Hugging Face repo, 'hf://owner/name'");
    }
    // Checked last, so a bad option fails before a Hub request.
    const spec = typeof model === 'string' ? await resolveHubModel(model, { cache }) : model;
    for (const key of ['tokenizer', 'config']) {
      if (!isUrl(spec?.[key])) throw new TypeError(`model.${key} is required: the URL of the export's ${key}.json`);
    }
    if (!isUrl(spec.weights?.[quant])) {
      throw new TypeError(`model has no '${quant}' weights: set model.weights.${quant}, or pick another quant`);
    }
    if (spec.encoder !== undefined && !isUrl(spec.encoder?.[quant])) {
      throw new TypeError(`model.encoder has no '${quant}' weights: set model.encoder.${quant}`);
    }

    const stt = new GraphonSTT(new WorkerClient(workerUrl, 'GraphonSTT'));
    try {
      const reply = await stt.#client.request(
        {
          type: 'stt_init',
          options: {
            quant,
            model: {
              weights: { [quant]: resolveUrl(spec.weights[quant]) },
              ...(spec.encoder ? { encoder: { [quant]: resolveUrl(spec.encoder[quant]) } } : {}),
              tokenizer: resolveUrl(spec.tokenizer),
              config: resolveUrl(spec.config),
            },
            cache,
            ...wasmUrls(options),
            threads,
          },
        },
        { onProgress },
      );
      Object.assign(stt, reply);
      return stt;
    } catch (e) {
      stt.dispose();
      throw e;
    }
  }

  /** @private Use `GraphonSTT.load`. */
  constructor(client) {
    this.#client = client;
  }

  /**
   * Start a stream of audio, from a microphone or a file: push its samples as they arrive.
   * Any number of sessions can run on one model.
   *
   * @param {{ sampleRate?: number }} [options] The rate of the audio that will be pushed, in
   *   Hz; the model's own when left out.
   * @returns {Promise<GraphonSession>}
   */
  async session({ sampleRate = this.sampleRate } = {}) {
    if (!(Number.isInteger(sampleRate) && sampleRate > 0)) {
      throw new TypeError(`sampleRate must be a positive whole number of Hz, got ${JSON.stringify(sampleRate)}`);
    }
    const id = await this.#client.request({ type: 'stt_session', sampleRate });
    return new GraphonSession(this.#client, id);
  }

  /**
   * Transcribe a whole recording of mono samples, a second at a time through a session of its
   * own, so the words are those it gives live. `signal` stops it; the words so far are returned.
   *
   * @param {Float32Array | number[]} pcm
   * @param {{ sampleRate?: number, signal?: AbortSignal }} [options]
   * @returns {Promise<import('./index.js').TranscribedWord[]>}
   */
  async transcribe(pcm, { sampleRate = this.sampleRate, signal } = {}) {
    const session = await this.session({ sampleRate });
    const words = [];
    try {
      for (let at = 0; at < pcm.length; at += sampleRate) {
        if (signal?.aborted) return words;
        words.push(...(await session.push(pcm.slice(at, at + sampleRate))));
      }
      words.push(...(await session.flush()));
      return words;
    } finally {
      await session.close();
    }
  }

  /** Stop the worker and free the model. Every pending request fails. */
  dispose() {
    this.#client.dispose();
  }
}

/** One stream of audio on a `GraphonSTT`. Calls run in the order they are made. */
export class GraphonSession {
  #client;
  #id;
  #closed = false;

  /**
   * The probability that the speaker stays silent for each of `GraphonSTT.inactivityWindows`,
   * after the last push or flush; empty before the first step and for a model without
   * end-of-turn heads.
   * @type {number[]}
   */
  inactivity = [];

  /** @private Use `GraphonSTT.session`. */
  constructor(client, id) {
    this.#client = client;
    this.#id = id;
  }

  /**
   * Feed mono samples in [-1, 1] at the session's rate, in pieces of any length. Resolves to the
   * words the model finished writing, which run `GraphonSTT.delay` behind the audio.
   *
   * @param {Float32Array | number[]} pcm
   * @returns {Promise<import('./index.js').TranscribedWord[]>}
   */
  push(pcm) {
    // Copied, so the caller's buffer stays usable, then transferred.
    const samples = Float32Array.from(pcm);
    return this.#run({ type: 'stt_push', pcm: samples }, [samples.buffer]);
  }

  /**
   * Bring out the last words of the audio pushed so far, by running the model's delay on
   * silence. The session carries on after it: a flush ends a turn, not the session.
   *
   * @returns {Promise<import('./index.js').TranscribedWord[]>}
   */
  flush() {
    return this.#run({ type: 'stt_flush' }, []);
  }

  /**
   * Whether the speaker has likely finished a turn: the longest window's probability of silence,
   * after the last push, is past `threshold`. Always false for a model without end-of-turn heads.
   */
  turnEnded(threshold = 0.5) {
    return (this.inactivity.at(-1) ?? 0) > threshold;
  }

  /** Free the session. */
  close() {
    if (this.#closed) return Promise.resolve();
    this.#closed = true;
    return this.#client.request({ type: 'stt_close', session: this.#id }).catch(() => {});
  }

  async #run(message, transfer) {
    if (this.#closed) throw new Error('this session is closed');
    const { words, inactivity } = await this.#client.request({ ...message, session: this.#id }, { transfer });
    this.inactivity = inactivity;
    return words;
  }
}
