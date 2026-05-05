const path = require('node:path')
const vscode = require('vscode')

let running = false
let clientId = null
let loopPromise = null
let lastError = null
let autoStartPromise = null

function cfg() {
  const c = vscode.workspace.getConfiguration('localBridge')
  return {
    baseUrl: String(c.get('baseUrl') || 'http://127.0.0.1:8765').replace(/\/+$/, ''),
    token: String(c.get('token') || 'dev-bridge-token'),
    enableWrites: Boolean(c.get('enableWrites')),
    allowedWriteRoots: Array.isArray(c.get('allowedWriteRoots')) ? c.get('allowedWriteRoots') : [],
  }
}

function headers(token) {
  return {
    Authorization: `Bearer ${token}`,
    'Content-Type': 'application/json',
  }
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function toAbsPath(maybePath) {
  if (path.isAbsolute(maybePath)) return maybePath
  const folder = vscode.workspace.workspaceFolders?.[0]
  if (!folder) return maybePath
  return path.join(folder.uri.fsPath, maybePath)
}

function getAllowedRoots(config) {
  if (config.allowedWriteRoots.length > 0) return config.allowedWriteRoots.map((p) => path.resolve(p))
  const folders = vscode.workspace.workspaceFolders || []
  if (folders.length > 0) return folders.map((f) => path.resolve(f.uri.fsPath))

  // Fallback for extension dev host without an opened workspace folder.
  // This keeps writes constrained to the repository that contains this extension.
  return [path.resolve(__dirname, '../../../')]
}

function isSubPath(parent, child) {
  const rel = path.relative(parent, child)
  return rel && !rel.startsWith('..') && !path.isAbsolute(rel)
}

function canWritePath(targetPath, config) {
  const roots = getAllowedRoots(config)
  const abs = path.resolve(targetPath)
  for (const root of roots) {
    if (abs === root || isSubPath(root, abs)) return true
  }
  return false
}

async function bridgeRequest(config, method, pathname, body) {
  const res = await fetch(`${config.baseUrl}${pathname}`, {
    method,
    headers: headers(config.token),
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(`${res.status} ${res.statusText}: ${JSON.stringify(data)}`)
  }
  return data
}

async function runFirstAvailableCommand(candidates, trace, ...args) {
  const all = await vscode.commands.getCommands(true)
  for (const id of candidates) {
    if (!all.includes(id)) continue
    try {
      await vscode.commands.executeCommand(id, ...args)
      trace.push({ command: id, ok: true })
      return id
    } catch (err) {
      trace.push({ command: id, ok: false, error: err?.message || String(err) })
    }
  }
  return null
}

async function runCommandWithTimeout(command, timeoutMs, ...args) {
  return Promise.race([
    vscode.commands.executeCommand(command, ...args),
    new Promise((_, reject) => {
      setTimeout(() => reject(new Error(`command timeout: ${command}`)), timeoutMs)
    }),
  ])
}

async function runDirectChatSend(text, trace) {
  const all = await vscode.commands.getCommands(true)
  const candidates = [
    { id: 'aichat.newfollowupaction', args: [text] },
    { id: 'aichat.newchataction', args: [text] },
    { id: 'composer.newAgentChat', args: [text] },
    { id: 'workbench.action.chat.testOpenWithPrompt', args: [text] },
  ]
  for (const c of candidates) {
    if (!all.includes(c.id)) continue
    try {
      await runCommandWithTimeout(c.id, 1500, ...c.args)
      trace.push({ command: c.id, ok: true, mode: 'direct_send' })
      return c.id
    } catch (err) {
      trace.push({ command: c.id, ok: false, mode: 'direct_send', error: err?.message || String(err) })
    }
  }
  return null
}

async function captureChatSnapshot(payload, trace) {
  const maxChars = Math.max(200, Math.min(200000, Number(payload.maxChars || 12000)))
  const all = await vscode.commands.getCommands(true)

  // Try to focus chat surface first to avoid capturing currently active code editor.
  for (const focusCmd of [
    'workbench.panel.chat.view.copilot.focus',
    'workbench.action.chat.open',
    'aichat.newfollowupaction',
  ]) {
    if (!all.includes(focusCmd)) continue
    try {
      if (focusCmd === 'aichat.newfollowupaction') {
        await runCommandWithTimeout(focusCmd, 1200, '')
      } else {
        await runCommandWithTimeout(focusCmd, 1200)
      }
      trace.push({ command: focusCmd, ok: true, mode: 'capture_focus' })
      break
    } catch (err) {
      trace.push({ command: focusCmd, ok: false, mode: 'capture_focus', error: err?.message || String(err) })
    }
  }

  // Prefer opening the current chat as an editor tab, then read that document.
  if (all.includes('composer.openChatAsEditor')) {
    try {
      await runCommandWithTimeout('composer.openChatAsEditor', 3000)
      trace.push({ command: 'composer.openChatAsEditor', ok: true, mode: 'capture' })
    } catch (err) {
      trace.push({
        command: 'composer.openChatAsEditor',
        ok: false,
        mode: 'capture',
        error: err?.message || String(err),
      })
    }
  } else {
    trace.push({ command: 'composer.openChatAsEditor', ok: false, mode: 'capture', error: 'not available' })
  }

  await delay(120)
  const editor = vscode.window.activeTextEditor
  if (!editor) throw new Error('no active editor after chat capture attempt')

  const doc = editor.document
  const text = doc.getText()
  return {
    uri: doc.uri.toString(),
    languageId: doc.languageId,
    length: text.length,
    content: text.slice(0, maxChars),
    truncated: text.length > maxChars,
    trace,
  }
}

async function executeCommandMessage(message, config) {
  const cmd = message.type
  const payload = message.payload || {}

  if (cmd === 'command/open_file') {
    const p = toAbsPath(String(payload.path || ''))
    const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(p))
    const editor = await vscode.window.showTextDocument(doc, { preview: payload.preview !== false })
    const line = Math.max(0, Number(payload.line || 0))
    const col = Math.max(0, Number(payload.column || 0))
    const pos = new vscode.Position(line, col)
    editor.selection = new vscode.Selection(pos, pos)
    editor.revealRange(new vscode.Range(pos, pos))
    return { opened: p, line, column: col }
  }

  if (cmd === 'command/read_file') {
    const p = toAbsPath(String(payload.path || ''))
    const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(p))
    const text = doc.getText()
    const maxChars = Math.max(200, Number(payload.maxChars || 4000))
    return {
      path: p,
      content: text.slice(0, maxChars),
      truncated: text.length > maxChars,
      length: text.length,
    }
  }

  if (cmd === 'command/apply_edit') {
    if (!config.enableWrites) throw new Error('writes disabled by localBridge.enableWrites=false')
    const p = toAbsPath(String(payload.path || ''))
    if (!canWritePath(p, config)) throw new Error(`write denied for path: ${p}`)

    const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(p))
    const edit = new vscode.WorkspaceEdit()
    const s = payload.rangeStart || { line: 0, character: 0 }
    const e = payload.rangeEnd || s
    const start = new vscode.Position(Number(s.line || 0), Number(s.character || 0))
    const end = new vscode.Position(Number(e.line || 0), Number(e.character || 0))
    const text = String(payload.text || '')
    edit.replace(doc.uri, new vscode.Range(start, end), text)

    const ok = await vscode.workspace.applyEdit(edit)
    if (!ok) throw new Error('workspace.applyEdit returned false')
    if (payload.save !== false) await doc.save()
    return { path: p, saved: payload.save !== false }
  }

  if (cmd === 'command/run_vscode_command') {
    const command = String(payload.command || '')
    const args = Array.isArray(payload.args) ? payload.args : []
    const allowList = new Set(['workbench.action.files.save', 'workbench.action.files.saveAll'])
    if (!allowList.has(command)) throw new Error(`command not allowed: ${command}`)
    await vscode.commands.executeCommand(command, ...args)
    return { command, ok: true }
  }

  if (cmd === 'command/list_commands') {
    const all = await vscode.commands.getCommands(true)
    const query = String(payload.query || '').trim().toLowerCase()
    const limit = Math.max(10, Math.min(500, Number(payload.limit || 200)))
    const list = query ? all.filter((x) => x.toLowerCase().includes(query)) : all
    return {
      total: all.length,
      returned: Math.min(limit, list.length),
      commands: list.slice(0, limit),
    }
  }

  if (cmd === 'command/chat_send') {
    const text = String(payload.text || '').trim()
    if (!text) throw new Error('payload.text is required')

    const submit = payload.submit !== false
    const newChat = payload.newChat === true
    const trace = []

    if (submit) {
      const sentBy = await runDirectChatSend(text, trace)
      if (sentBy) {
        return {
          submitted: true,
          textLength: text.length,
          method: 'direct_send_command',
          sentBy,
          trace,
        }
      }
    }

    if (newChat) {
      await runFirstAvailableCommand(
        [
          'cursor.newChat',
          'cursor.chat.new',
          'workbench.action.chat.newChat',
          'workbench.panel.chat.view.copilot.focus',
        ],
        trace,
      )
      await delay(100)
    }

    const focusCmd = await runFirstAvailableCommand(
      [
        'workbench.panel.chat.view.copilot.focus',
        'aichat.newfollowupaction',
        'cursor.focusChatInput',
        'cursor.chat.focusInput',
        'workbench.action.chat.open',
      ],
      trace,
    )
    if (!focusCmd) {
      throw new Error('No available chat focus command found in current IDE.')
    }

    // Prefer direct typing to current focused input.
    const activeBefore = vscode.window.activeTextEditor
    const beforeUri = activeBefore?.document?.uri?.toString() || null
    const beforeVersion = activeBefore?.document?.version ?? null

    try {
      await vscode.commands.executeCommand('type', { text: submit ? `${text}\n` : text })
      trace.push({ command: 'type', ok: true })

      // Guard: if typing landed in the same text editor, revert it to avoid polluting code files.
      const activeAfter = vscode.window.activeTextEditor
      const afterUri = activeAfter?.document?.uri?.toString() || null
      const afterVersion = activeAfter?.document?.version ?? null
      if (
        beforeUri &&
        afterUri &&
        beforeUri === afterUri &&
        typeof beforeVersion === 'number' &&
        typeof afterVersion === 'number' &&
        afterVersion > beforeVersion
      ) {
        await vscode.commands.executeCommand('undo')
        trace.push({ command: 'undo', ok: true })
        throw new Error('typing landed in editor, reverted')
      }
    } catch (err) {
      trace.push({ command: 'type', ok: false, error: err?.message || String(err) })
      // Fallback: clipboard + paste + optional enter.
      await vscode.env.clipboard.writeText(text)
      trace.push({ command: 'clipboard.writeText', ok: true })
      const activeBeforePaste = vscode.window.activeTextEditor
      const beforePasteUri = activeBeforePaste?.document?.uri?.toString() || null
      const beforePasteVersion = activeBeforePaste?.document?.version ?? null
      await vscode.commands.executeCommand('editor.action.clipboardPasteAction')
      trace.push({ command: 'editor.action.clipboardPasteAction', ok: true })
      if (submit) {
        try {
          await vscode.commands.executeCommand('type', { text: '\n' })
          trace.push({ command: 'type(enter)', ok: true })
        } catch (enterErr) {
          trace.push({ command: 'type(enter)', ok: false, error: enterErr?.message || String(enterErr) })
        }
      }
      const activeAfterPaste = vscode.window.activeTextEditor
      const afterPasteUri = activeAfterPaste?.document?.uri?.toString() || null
      const afterPasteVersion = activeAfterPaste?.document?.version ?? null
      if (
        beforePasteUri &&
        afterPasteUri &&
        beforePasteUri === afterPasteUri &&
        typeof beforePasteVersion === 'number' &&
        typeof afterPasteVersion === 'number' &&
        afterPasteVersion > beforePasteVersion
      ) {
        await vscode.commands.executeCommand('undo')
        trace.push({ command: 'undo(after_paste)', ok: true })
        throw new Error('paste landed in editor, reverted')
      }
    }

    return {
      submitted: submit,
      textLength: text.length,
      method: 'focus_and_type',
      trace,
    }
  }

  if (cmd === 'command/chat_capture') {
    const trace = []
    return captureChatSnapshot(payload, trace)
  }

  throw new Error(`unknown command type: ${cmd}`)
}

async function pollLoop(context) {
  while (running) {
    const config = cfg()
    try {
      const poll = await bridgeRequest(
        config,
        'GET',
        `/poll?clientId=${encodeURIComponent(clientId)}&timeoutMs=20000`,
      )

      const messages = Array.isArray(poll.messages) ? poll.messages : []
      for (const message of messages) {
        if (!running) break
        try {
          const result = await executeCommandMessage(message, config)
          await bridgeRequest(config, 'POST', '/reply', {
            fromClientId: clientId,
            toClientId: message.fromClientId,
            requestId: message.requestId,
            type: 'reply/success',
            ok: true,
            payload: result,
          })
        } catch (err) {
          await bridgeRequest(config, 'POST', '/reply', {
            fromClientId: clientId,
            toClientId: message.fromClientId,
            requestId: message.requestId,
            type: 'reply/error',
            ok: false,
            payload: { error: err?.message || String(err) },
          })
        }
      }
    } catch (err) {
      lastError = err?.message || String(err)
      await delay(1500)
    }
  }
  context.workspaceState.update('localBridge.lastError', lastError)
}

async function start(context) {
  if (running) return
  const config = cfg()
  const savedClientId = context.globalState.get('localBridge.clientId')
  const reg = await bridgeRequest(config, 'POST', '/register', {
    role: 'ide',
    clientId: savedClientId || undefined,
  })
  clientId = reg.clientId
  await context.globalState.update('localBridge.clientId', clientId)
  running = true
  loopPromise = pollLoop(context)
}

async function ensureStarted(context) {
  if (autoStartPromise) return autoStartPromise
  autoStartPromise = (async () => {
    while (!running) {
      try {
        await start(context)
        lastError = null
        break
      } catch (err) {
        lastError = err?.message || String(err)
        await delay(2000)
      }
    }
  })()
  await autoStartPromise
  autoStartPromise = null
}

async function stop() {
  running = false
  if (loopPromise) {
    await Promise.race([loopPromise, delay(3000)])
  }
}

function status() {
  return {
    running,
    clientId,
    lastError,
  }
}

function activate(context) {
  context.subscriptions.push(
    vscode.commands.registerCommand('localBridge.start', async () => {
      await ensureStarted(context)
      vscode.window.showInformationMessage('Local Bridge started.')
    }),
    vscode.commands.registerCommand('localBridge.stop', async () => {
      await stop()
      vscode.window.showInformationMessage('Local Bridge stopped.')
    }),
    vscode.commands.registerCommand('localBridge.status', async () => {
      const s = status()
      vscode.window.showInformationMessage(
        `Local Bridge running=${s.running}, clientId=${s.clientId || 'n/a'}, lastError=${s.lastError || 'none'}`,
      )
    }),
  )

  void ensureStarted(context)
}

function deactivate() {
  return stop()
}

module.exports = {
  activate,
  deactivate,
}
