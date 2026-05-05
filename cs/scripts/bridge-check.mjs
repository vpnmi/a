const BASE = (process.env.BRIDGE_URL || 'http://127.0.0.1:8765').replace(/\/+$/, '')
const TOKEN = process.env.BRIDGE_TOKEN || 'dev-bridge-token'

async function req(path, method, body) {
  const res = await fetch(`${BASE}${path}`, {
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

async function main() {
  const health = await req('/health', 'GET')
  console.log(`bridge ok, clients=${health.clients}`)
  if (Number(health.clients) < 1) {
    console.log('No IDE client connected yet. Open extension host (F5) and wait a few seconds.')
  }
}

main().catch((e) => {
  console.error(e?.message || e)
  process.exitCode = 1
})
