const BASE = (process.env.BRIDGE_URL || 'http://127.0.0.1:8765').replace(/\/+$/, '')
const TOKEN = process.env.BRIDGE_TOKEN || 'dev-bridge-token'
const text = process.argv.slice(2).join(' ').trim() || 'Bridge chat test from Codex'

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

async function waitReply(clientId, requestId, timeoutMs = 15000) {
  const start = Date.now()
  while (Date.now() - start < timeoutMs) {
    const out = await req(`/poll?clientId=${encodeURIComponent(clientId)}&timeoutMs=3000`, 'GET')
    const msg = (out.messages || []).find((m) => m.requestId === requestId)
    if (msg) return msg
  }
  throw new Error('timeout waiting chat_send reply')
}

async function main() {
  const reg = await req('/register', 'POST', { role: 'controller' })
  const requestId = crypto.randomUUID()
  await req('/send', 'POST', {
    fromClientId: reg.clientId,
    toRole: 'ide',
    requestId,
    type: 'command/chat_send',
    payload: {
      text,
      submit: true,
      newChat: false,
    },
  })
  const reply = await waitReply(reg.clientId, requestId)
  console.log(JSON.stringify(reply, null, 2))
  if (!reply.ok) process.exitCode = 2
}

main().catch((err) => {
  console.error(err?.message || err)
  process.exitCode = 1
})
