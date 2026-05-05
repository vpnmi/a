const API_BASE = process.env.CURSOR_API_BASE || 'https://api.cursor.com'
const API_KEY = process.env.CURSOR_API_KEY
const REPO_URL = process.env.CURSOR_REPO_URL || process.env.CURSOR_REPO
const BASE_REF = process.env.CURSOR_BASE_REF || 'main'
const MODEL = process.env.CURSOR_MODEL || 'auto'

const initialPrompt =
  process.argv[2] ||
  'Create a file named BRIDGE_TEST.md in the repository root and write one sentence: "Bridge test from external tool."'
const followupPrompt =
  process.argv[3] ||
  'Then append another line: "Follow-up command received successfully."'

function required(name, value) {
  if (!value) {
    throw new Error(`Missing required value: ${name}`)
  }
}

async function cursorFetch(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      Authorization: `Bearer ${API_KEY}`,
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
  })

  const raw = await res.text()
  let json = null
  try {
    json = raw ? JSON.parse(raw) : null
  } catch {
    json = null
  }

  if (!res.ok) {
    const message = json ? JSON.stringify(json) : raw
    throw new Error(`HTTP ${res.status} ${res.statusText}: ${message}`)
  }
  return json
}

async function main() {
  required('CURSOR_API_KEY', API_KEY)
  required('CURSOR_REPO_URL (or CURSOR_REPO)', REPO_URL)

  console.log('Launching background agent...')
  const launchBody = {
    prompt: { text: initialPrompt },
    source: { repository: REPO_URL, ref: BASE_REF },
    model: MODEL,
    target: {
      autoCreatePr: false,
      branchName: `bridge-test-${Date.now()}`,
    },
  }

  const launch = await cursorFetch('/v0/agents', {
    method: 'POST',
    body: JSON.stringify(launchBody),
  })

  const agentId = launch?.id
  required('agent id from launch response', agentId)
  console.log(`Agent launched: ${agentId}`)

  console.log('Sending follow-up prompt...')
  await cursorFetch(`/v0/agents/${agentId}/followup`, {
    method: 'POST',
    body: JSON.stringify({
      prompt: { text: followupPrompt },
    }),
  })
  console.log('Follow-up sent.')

  console.log('Waiting 8 seconds before fetching conversation...')
  await new Promise((resolve) => setTimeout(resolve, 8000))

  const conversation = await cursorFetch(`/v0/agents/${agentId}/conversation`, {
    method: 'GET',
  })

  const messages = Array.isArray(conversation?.messages) ? conversation.messages : []
  console.log(`Conversation messages: ${messages.length}`)
  const tail = messages.slice(-6)
  for (const msg of tail) {
    const t = msg?.type || 'message'
    const txt = (msg?.text || '').replace(/\s+/g, ' ').trim()
    console.log(`- [${t}] ${txt.slice(0, 220)}`)
  }

  console.log('\nBridge test completed.')
  console.log(`Agent ID: ${agentId}`)
}

main().catch((err) => {
  console.error('\nBridge test failed.')
  console.error(err?.message || err)
  process.exitCode = 1
})
