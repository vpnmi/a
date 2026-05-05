import http from 'node:http'
import { randomUUID } from 'node:crypto'
import { URL } from 'node:url'

const PORT = Number(process.env.BRIDGE_PORT || 8765)
const HOST = process.env.BRIDGE_HOST || '127.0.0.1'
const TOKEN = process.env.BRIDGE_TOKEN || 'dev-bridge-token'

const clients = new Map()
const queues = new Map()
const waiters = new Map()

function json(res, status, data) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' })
  res.end(JSON.stringify(data))
}

function unauthorized(res) {
  json(res, 401, { error: 'unauthorized' })
}

function getQueue(clientId) {
  if (!queues.has(clientId)) queues.set(clientId, [])
  return queues.get(clientId)
}

function parseBody(req) {
  return new Promise((resolve, reject) => {
    let raw = ''
    req.on('data', (chunk) => {
      raw += chunk
      if (raw.length > 2 * 1024 * 1024) {
        reject(new Error('payload too large'))
      }
    })
    req.on('end', () => {
      if (!raw) return resolve({})
      try {
        resolve(JSON.parse(raw))
      } catch {
        reject(new Error('invalid json'))
      }
    })
    req.on('error', reject)
  })
}

function pushMessage(targetClientId, msg) {
  const queue = getQueue(targetClientId)
  queue.push(msg)
  const waiter = waiters.get(targetClientId)
  if (waiter) {
    waiters.delete(targetClientId)
    const next = queue.splice(0, queue.length)
    waiter(next)
  }
}

function isAuthorized(req) {
  const header = req.headers.authorization || ''
  return header === `Bearer ${TOKEN}`
}

function getRecipients({ toClientId, toRole }) {
  if (toClientId) return [toClientId]
  if (toRole) {
    const ids = []
    for (const [id, c] of clients.entries()) {
      if (c.role === toRole) ids.push(id)
    }
    return ids
  }
  return []
}

function cleanupInactiveClients() {
  const now = Date.now()
  for (const [id, c] of clients.entries()) {
    if (now - c.lastSeen > 15 * 60 * 1000) {
      clients.delete(id)
      queues.delete(id)
      waiters.delete(id)
    }
  }
}

setInterval(cleanupInactiveClients, 60 * 1000).unref()

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url || '/', `http://${req.headers.host || `${HOST}:${PORT}`}`)
  const { pathname } = url

  if (req.method === 'GET' && pathname === '/health') {
    return json(res, 200, { ok: true, clients: clients.size })
  }

  if (!isAuthorized(req)) return unauthorized(res)

  try {
    if (req.method === 'POST' && pathname === '/register') {
      const body = await parseBody(req)
      if (!body.role) return json(res, 400, { error: 'role is required' })

      const clientId = body.clientId || randomUUID()
      clients.set(clientId, {
        role: String(body.role),
        lastSeen: Date.now(),
      })
      getQueue(clientId)
      return json(res, 200, { clientId, role: body.role })
    }

    if (req.method === 'POST' && pathname === '/heartbeat') {
      const body = await parseBody(req)
      const c = clients.get(body.clientId)
      if (!c) return json(res, 404, { error: 'client not found' })
      c.lastSeen = Date.now()
      return json(res, 200, { ok: true })
    }

    if (req.method === 'POST' && pathname === '/send') {
      const body = await parseBody(req)
      const sender = clients.get(body.fromClientId)
      if (!sender) return json(res, 404, { error: 'sender not registered' })

      const recipients = getRecipients(body)
      if (recipients.length === 0) return json(res, 404, { error: 'no recipients found' })

      const message = {
        messageId: randomUUID(),
        requestId: body.requestId || randomUUID(),
        fromClientId: body.fromClientId,
        type: body.type || 'message',
        payload: body.payload || {},
        createdAt: new Date().toISOString(),
      }

      for (const targetClientId of recipients) {
        pushMessage(targetClientId, message)
      }

      return json(res, 200, { ok: true, delivered: recipients.length, message })
    }

    if (req.method === 'POST' && pathname === '/reply') {
      const body = await parseBody(req)
      const sender = clients.get(body.fromClientId)
      if (!sender) return json(res, 404, { error: 'sender not registered' })
      if (!body.toClientId) return json(res, 400, { error: 'toClientId is required' })

      const message = {
        messageId: randomUUID(),
        requestId: body.requestId || randomUUID(),
        fromClientId: body.fromClientId,
        type: body.type || 'reply',
        payload: body.payload || {},
        ok: body.ok !== false,
        createdAt: new Date().toISOString(),
      }
      pushMessage(body.toClientId, message)
      return json(res, 200, { ok: true })
    }

    if (req.method === 'GET' && pathname === '/poll') {
      const clientId = url.searchParams.get('clientId')
      const timeoutMs = Math.min(30000, Math.max(1000, Number(url.searchParams.get('timeoutMs') || 20000)))
      if (!clientId) return json(res, 400, { error: 'clientId is required' })
      const c = clients.get(clientId)
      if (!c) return json(res, 404, { error: 'client not registered' })
      c.lastSeen = Date.now()

      const queue = getQueue(clientId)
      if (queue.length > 0) {
        const items = queue.splice(0, queue.length)
        return json(res, 200, { messages: items })
      }

      const timer = setTimeout(() => {
        waiters.delete(clientId)
        json(res, 200, { messages: [] })
      }, timeoutMs)

      waiters.set(clientId, (items) => {
        clearTimeout(timer)
        json(res, 200, { messages: items })
      })
      return
    }

    return json(res, 404, { error: 'not found' })
  } catch (error) {
    return json(res, 400, { error: error.message || 'bad request' })
  }
})

server.listen(PORT, HOST, () => {
  process.stdout.write(`local-ide-bridge running at http://${HOST}:${PORT}\n`)
})
