/**
 * Wake receiver for DeepSeek Harness (PAOE bundled adapter).
 *
 * Ported from PAOE's self-authored `dsh-wake-receiver/v1` source with zero
 * third-party dependencies and no machine-specific paths or credentials.
 *
 * One loopback HTTP endpoint (`127.0.0.1` only) that admits an outside message
 * as a user prompt in an existing Session:
 *   GET  /health  -> { ok, schema, pid, startedAt, heartbeatAt, service }
 *   POST /wake    -> { ok, accepted, sessionId, requestId, mode, note }
 *
 * Every route requires `Authorization: Bearer <secret>` and refuses browser
 * `Origin` headers. Repeating the same `(sessionId, requestId)` after an
 * accepted admission returns an idempotent receipt without submitting a second
 * prompt to `sessionController`.
 *
 * Discovery: `<DSH_HOME>/wake-receiver/receiver.json` is written once on startup
 * (zero periodic disk writes while idle) with the loopback URL, owner-only
 * secret file, process PID, `startedAt`, `heartbeatAt` (initial timestamp for
 * backward compatibility with older readers), and `liveness: "pid-and-health"`.
 * Liveness is checked on demand via local PID existence or `GET /health`. On
 * clean unload, idle keep-alive sockets are closed immediately so the listening
 * port is reclaimed promptly, and `receiver.json` is removed if owned by this
 * PID.
 *
 * Semantics: `accepted` means the prompt entered the Session inbox. It does not
 * mean the model consumed it or finished work. STOP enforcement remains on the
 * PAOE caller side before any HTTP call is sent.
 *
 * @module
 */
import { createServer } from 'node:http'
import { randomBytes, randomUUID, timingSafeEqual } from 'node:crypto'
import { mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { homedir } from 'node:os'

/** Wire schema of the receiver discovery record. */
const SCHEMA = 'dsh-wake-receiver/v1'

/** Plugin row name. */
const name = 'wake-receiver'

/** The Session controller owns prompt admission and cold resume. */
const inject = ['sessionController']

/** Accepted values for the delivery mode. */
const MODES = new Set(['queue', 'steer'])

/** Default upper bound on remembered accepted `(sessionId, requestId)` receipts. */
const DEFAULT_MAX_IDEMPOTENCY_ENTRIES = 512

const DEFAULTS = {
  /** Loopback address; a wake receiver never binds a public interface. */
  host: '127.0.0.1',
  /** Port; 0 asks the OS for an ephemeral port and the record reports it. */
  port: 8791,
  /** Largest accepted JSON request body. */
  maxBodyBytes: 262144,
  /** Largest accepted prompt text, in characters. */
  maxTextChars: 32768,
  /** How long one admission may take before the caller gives up. */
  admissionTimeoutMs: 30000,
  /** Maximum remembered accepted `(sessionId, requestId)` receipts (bounded FIFO). */
  maxIdempotencyEntries: DEFAULT_MAX_IDEMPOTENCY_ENTRIES
}

/**
 * Resolve the state directory shared by the receiver and its local callers.
 * Supports non-ASCII and space-containing `DSH_HOME` paths.
 * @returns {string} absolute directory path.
 */
function stateDirectory() {
  const home = process.env.DSH_HOME && process.env.DSH_HOME.length > 0
    ? process.env.DSH_HOME
    : join(homedir(), '.dsh')
  return join(home, 'wake-receiver')
}

/**
 * Read the owner-only secret, creating a 64-hex-char secret on first use.
 * @param {string} directory - receiver state directory.
 * @returns {{ file: string, secret: string }}
 */
function ensureSecret(directory) {
  const file = join(directory, 'secret')
  try {
    const existing = readFileSync(file, 'utf8').trim()
    if (existing.length >= 32) return { file, secret: existing }
  } catch (error) {
    if (error?.code !== 'ENOENT') throw error
  }
  const secret = randomBytes(32).toString('hex')
  writeFileSync(file, `${secret}\n`, { mode: 0o600 })
  return { file, secret }
}

/**
 * Write one JSON response with no caching.
 * @param {import('node:http').ServerResponse} response
 * @param {number} status
 * @param {object} body
 */
function sendJson(response, status, body) {
  const text = `${JSON.stringify(body)}\n`
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'content-length': Buffer.byteLength(text)
  })
  response.end(text)
}

/**
 * Compare a presented bearer token against the secret in constant time.
 * @param {string | undefined} header
 * @param {string} secret
 * @returns {boolean}
 */
function authorized(header, secret) {
  if (typeof header !== 'string') return false
  const match = /^Bearer\s+(\S+)$/u.exec(header.trim())
  if (match === null) return false
  const presented = Buffer.from(match[1], 'utf8')
  const expected = Buffer.from(secret, 'utf8')
  if (presented.length !== expected.length) return false
  return timingSafeEqual(presented, expected)
}

/**
 * Read one bounded request body and parse it as a JSON object.
 * @param {import('node:http').IncomingMessage} request
 * @param {number} limit
 * @returns {Promise<Record<string, unknown>>}
 */
function readJsonBody(request, limit) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let size = 0
    request.on('data', (chunk) => {
      size += chunk.length
      if (size > limit) {
        reject(Object.assign(new Error('request body too large'), { status: 413, code: 'wake/body-too-large' }))
        request.destroy()
        return
      }
      chunks.push(chunk)
    })
    request.on('end', () => {
      const text = Buffer.concat(chunks).toString('utf8').trim()
      if (text === '') {
        resolve({})
        return
      }
      try {
        const value = JSON.parse(text)
        if (typeof value !== 'object' || value === null || Array.isArray(value)) {
          reject(Object.assign(new Error('body must be a JSON object'), { status: 400, code: 'wake/body-invalid' }))
          return
        }
        resolve(value)
      } catch {
        reject(Object.assign(new Error('body must be valid JSON'), { status: 400, code: 'wake/body-invalid' }))
      }
    })
    request.on('error', reject)
  })
}

/**
 * Validate and normalise one wake request.
 * @param {Record<string, unknown>} body
 * @param {typeof DEFAULTS} options
 */
function admissionRequest(body, options) {
  const sessionId = typeof body.sessionId === 'string' ? body.sessionId.trim() : ''
  const text = typeof body.text === 'string' ? body.text : ''
  const mode = body.mode === undefined ? 'queue' : body.mode
  if (sessionId === '') throw Object.assign(new Error('sessionId is required'), { status: 400, code: 'wake/session-required' })
  if (text.trim() === '') throw Object.assign(new Error('text is required'), { status: 400, code: 'wake/text-required' })
  if (text.length > options.maxTextChars) throw Object.assign(new Error('text is too long'), { status: 413, code: 'wake/text-too-long' })
  if (!MODES.has(mode)) throw Object.assign(new Error('mode must be queue or steer'), { status: 400, code: 'wake/mode-invalid' })
  const requestId = typeof body.requestId === 'string' && body.requestId.trim() !== ''
    ? body.requestId.trim()
    : randomUUID()
  return {
    requestId,
    request: {
      sessionId,
      content: [{ type: 'text', text }],
      mode,
      requestId
    }
  }
}

/**
 * Map one thrown value to an HTTP status and a stable wire code.
 * @param {unknown} error
 */
function failureOf(error) {
  const code = typeof error?.code === 'string' ? error.code : 'wake/failed'
  let status = typeof error?.status === 'number' ? error.status : 500
  if (code.endsWith('/not-found')) status = 404
  else if (code === 'session/agent-busy') status = 409
  else if (code === 'gateway/bad-request') status = 400
  return {
    status,
    body: {
      ok: false,
      accepted: false,
      retry: status === 409,
      code,
      reason: typeof error?.message === 'string' ? error.message : String(error)
    }
  }
}

/**
 * Record an accepted receipt in a bounded insertion-ordered cache so duplicate
 * `(sessionId, requestId)` deliveries return idempotently without re-submitting.
 * @param {Map<string, object>} cache
 * @param {string} key
 * @param {object} receipt
 */
function rememberReceipt(cache, key, receipt, limit) {
  if (cache.has(key)) cache.delete(key)
  cache.set(key, receipt)
  while (cache.size > limit) {
    const oldest = cache.keys().next().value
    cache.delete(oldest)
  }
}

/**
 * Start the loopback receiver and publish `receiver.json` once (no idle writes).
 * @param {object} ctx - composed Host context (`ctx.effect`, `ctx.get('sessionController')`).
 * @param {Partial<typeof DEFAULTS>} config - plugin row configuration.
 */
function apply(ctx, config = {}) {
  const options = { ...DEFAULTS, ...config }
  if (typeof options.host !== 'string' || options.host.trim() !== '127.0.0.1') {
    throw new Error('wake-receiver: host must be loopback 127.0.0.1')
  }
  options.host = '127.0.0.1'
  if (!Number.isInteger(options.port) || options.port < 0 || options.port > 65535) {
    throw new Error('wake-receiver: port must be an integer between 0 and 65535')
  }
  for (const key of ['maxBodyBytes', 'maxTextChars', 'admissionTimeoutMs', 'maxIdempotencyEntries']) {
    if (!Number.isInteger(options[key]) || options[key] <= 0) {
      throw new Error(`wake-receiver: ${key} must be a positive integer`)
    }
  }

  ctx.effect(() => {
    const directory = stateDirectory()
    mkdirSync(directory, { recursive: true })
    const { file: secretFile, secret } = ensureSecret(directory)
    const startedAt = new Date().toISOString()
    const record = join(directory, 'receiver.json')
    const admitted = new Map()
    const inFlight = new Map()

    const handler = async (request, response) => {
      try {
        if (typeof request.headers.origin === 'string' && request.headers.origin !== '') {
          sendJson(response, 403, { ok: false, code: 'wake/origin-refused', reason: 'a browser origin may not call the wake receiver' })
          return
        }
        if (!authorized(request.headers.authorization, secret)) {
          sendJson(response, 401, { ok: false, code: 'wake/unauthorized', reason: 'Authorization: Bearer <secret> is required' })
          return
        }
        const url = new URL(request.url ?? '/', 'http://127.0.0.1')
        if (request.method === 'GET' && url.pathname === '/health') {
          sendJson(response, 200, {
            ok: true,
            schema: SCHEMA,
            pid: process.pid,
            startedAt,
            heartbeatAt: new Date().toISOString(),
            service: ctx.get('sessionController') !== undefined
          })
          return
        }
        if (request.method === 'POST' && url.pathname === '/wake') {
          const body = await readJsonBody(request, options.maxBodyBytes)
          const { request: admission, requestId } = admissionRequest(body, options)
          const idempotencyKey = `${admission.sessionId}\0${requestId}`
          const existing = admitted.get(idempotencyKey)
          if (existing !== undefined) {
            sendJson(response, 200, { ...existing, duplicate: true })
            return
          }
          const pending = inFlight.get(idempotencyKey)
          if (pending !== undefined) {
            const receipt = await pending
            sendJson(response, 200, { ...receipt, duplicate: true })
            return
          }
          const controller = ctx.get('sessionController')
          if (controller === undefined) {
            sendJson(response, 503, { ok: false, accepted: false, retry: true, code: 'wake/unavailable', reason: 'the Session controller is not mounted' })
            return
          }
          const work = (async () => {
            const ack = await controller.prompt(admission, AbortSignal.timeout(options.admissionTimeoutMs))
            const receipt = {
              ok: true,
              accepted: ack?.accepted === true,
              sessionId: admission.sessionId,
              requestId,
              mode: admission.mode,
              note: 'accepted means admitted to the Session inbox, not consumed or completed'
            }
            if (receipt.accepted) rememberReceipt(admitted, idempotencyKey, receipt, options.maxIdempotencyEntries)
            return receipt
          })()
          inFlight.set(idempotencyKey, work)
          try {
            const receipt = await work
            sendJson(response, 200, receipt)
          } finally {
            inFlight.delete(idempotencyKey)
          }
          return
        }
        sendJson(response, 404, { ok: false, code: 'wake/route-not-found', reason: `no route ${request.method ?? 'GET'} ${url.pathname}` })
      } catch (error) {
        const failure = failureOf(error)
        if (failure.status >= 500) console.error('[dsh-wake-receiver] wake failed:', error)
        if (!response.headersSent) sendJson(response, failure.status, failure.body)
        else response.end()
      }
    }

    const server = createServer((request, response) => { void handler(request, response) })
    server.on('error', (error) => { console.error('[dsh-wake-receiver] listener error:', error) })
    server.listen(options.port, options.host, () => {
      const address = server.address()
      const port = typeof address === 'object' && address !== null ? address.port : options.port
      // Write receiver.json once on startup (no periodic heartbeat timer).
      // Keep `heartbeatAt: startedAt` for backward compatibility with older readers;
      // callers check local PID liveness or probe `GET /health` on demand.
      const published = {
        schema: SCHEMA,
        url: `http://${options.host}:${port}`,
        host: options.host,
        port,
        secretFile,
        pid: process.pid,
        startedAt,
        heartbeatAt: startedAt,
        liveness: 'pid-and-health'
      }
      const temporary = `${record}.${process.pid}.tmp`
      writeFileSync(temporary, `${JSON.stringify(published, null, 2)}\n`, { mode: 0o600 })
      renameSync(temporary, record)
      console.log(`[dsh-wake-receiver] listening on ${published.url}`)
    })

    return () => {
      server.close()
      server.closeIdleConnections?.()
      try {
        const current = JSON.parse(readFileSync(record, 'utf8'))
        if (current.pid === process.pid) unlinkSync(record)
      } catch {
        // A missing or replaced record belongs to another generation.
      }
    }
  }, 'wake-receiver: http')
}

export { name, inject, apply }
