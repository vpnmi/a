import { randomUUID } from 'node:crypto'

const BASE = (process.env.BRIDGE_URL || 'http://127.0.0.1:8765').replace(/\/+$/, '')
const TOKEN = process.env.BRIDGE_TOKEN || 'dev-bridge-token'
const TIMEOUT_MS = Number(process.env.BRIDGE_TIMEOUT_MS || 30000)

function usage() {
  console.log(
    'Usage: node scripts/bridge-send.mjs <commandType> <payloadJson>\n' +
      'Example: node scripts/bridge-send.mjs command/read_file "{\\"path\\":\\"src/main.js\\",\\"maxChars\\":1200}"',
  )
}

async function req(pathname, method, body) {
  const res = await fetch(`${BASE}${pathname}`, {
    method,
    headers: {
      Authorization: `Bearer ${TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: body ? JSON.stringify(body) : undefined,
  })
  const json = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}: ${JSON.stringify(json)}`)
  }
  return json
}

async function pollForReply(clientId, requestId, timeoutMs) {
  const start = Date.now()
  while (Date.now() - start < timeoutMs) {
    const out = await req(`/poll?clientId=${encodeURIComponent(clientId)}&timeoutMs=15000`, 'GET')
    const msgs = Array.isArray(out.messages) ? out.messages : []
    for (const msg of msgs) {
      if (msg.requestId === requestId && (msg.type === 'reply/success' || msg.type === 'reply/error')) {
        return msg
      }
    }
  }
  throw new Error(`timeout waiting reply for requestId=${requestId}`)
}

async function main() {
  const [, , commandType, payloadJson = '{}'] = process.argv
  if (!commandType) {
    usage()
    process.exitCode = 1
    return
  }

  let payload
  try {
    payload = JSON.parse(payloadJson)
  } catch {
    throw new Error('payloadJson must be valid JSON')
  }

  const reg = await req('/register', 'POST', { role: 'controller' })
  const controllerId = reg.clientId
  const requestId = randomUUID()

  await req('/send', 'POST', {
    fromClientId: controllerId,
    toRole: 'ide',
    requestId,
    type: commandType,
    payload,
  })

  console.log(`sent request ${requestId}, waiting reply...`)
  const reply = await pollForReply(controllerId, requestId, TIMEOUT_MS)
  console.log(JSON.stringify(reply, null, 2))

  if (!reply.ok) process.exitCode = 2
}

main().catch((err) => {
  console.error(err?.message || err)
  process.exitCode = 1
})
