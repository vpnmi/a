const BASE = (process.env.BRIDGE_URL || 'http://127.0.0.1:8765').replace(/\/+$/, '')
const TOKEN = process.env.BRIDGE_TOKEN || 'dev-bridge-token'
const timeoutMs = Number(process.env.BRIDGE_ROUNDTRIP_TIMEOUT_MS || 30000)
const probeIntervalMs = Number(process.env.BRIDGE_ROUNDTRIP_INTERVAL_MS || 2000)

const marker = `BRIDGE_RTT_${Date.now()}`
const text = process.argv.slice(2).join(' ').trim() || `请回复 ACK ${marker}`

async function req(pathname, method, body) {
  const res = await fetch(`${BASE}${pathname}`, {
    method,
    headers: {
      Authorization: `Bearer ${TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(`HTTP ${res.status}: ${JSON.stringify(data)}`)
  return data
}

async function waitReply(clientId, requestId, waitMs = 15000) {
  const start = Date.now()
  while (Date.now() - start < waitMs) {
    const out = await req(`/poll?clientId=${encodeURIComponent(clientId)}&timeoutMs=3000`, 'GET')
    const msg = (out.messages || []).find((m) => m.requestId === requestId)
    if (msg) return msg
  }
  throw new Error(`timeout waiting reply requestId=${requestId}`)
}

async function sendCommand(clientId, type, payload) {
  const requestId = crypto.randomUUID()
  await req('/send', 'POST', { fromClientId: clientId, toRole: 'ide', requestId, type, payload })
  return waitReply(clientId, requestId)
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function main() {
  const reg = await req('/register', 'POST', { role: 'controller' })
  const sent = await sendCommand(reg.clientId, 'command/chat_send', {
    text: `${text} ${marker}`,
    submit: true,
    newChat: true,
  })

  const start = Date.now()
  let lastCapture = null
  while (Date.now() - start < timeoutMs) {
    const cap = await sendCommand(reg.clientId, 'command/chat_capture', { maxChars: 20000 })
    lastCapture = cap
    const body = cap?.payload?.content || ''
    if (body.includes(marker)) {
      console.log(
        JSON.stringify(
          {
            ok: true,
            marker,
            sent,
            captureUri: cap?.payload?.uri,
            containsMarker: true,
          },
          null,
          2,
        ),
      )
      return
    }
    await sleep(probeIntervalMs)
  }

  console.log(
    JSON.stringify(
      {
        ok: false,
        marker,
        sent,
        lastCaptureUri: lastCapture?.payload?.uri,
        lastCaptureHead: (lastCapture?.payload?.content || '').slice(0, 500),
      },
      null,
      2,
    ),
  )
  process.exitCode = 2
}

main().catch((err) => {
  console.error(err?.message || err)
  process.exitCode = 1
})
