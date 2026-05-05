# Local IDE Bridge (MVP)

This is a local communication/control bridge so an external controller can send bounded commands to your local Cursor/VS Code instance and receive execution results.

## Components

- `bridge-server.mjs`: local message router (`http://127.0.0.1:8765` by default).
- `cursor-local-bridge-extension/`: IDE extension that polls bridge and executes commands.
- `../scripts/bridge-send.mjs`: CLI sender for command testing.

## Security Model

- All requests require `Authorization: Bearer <BRIDGE_TOKEN>`.
- IDE write operations are restricted:
  - `localBridge.enableWrites` controls whether edits are allowed.
  - `localBridge.allowedWriteRoots` limits writable paths.
- Only a small allow-list is enabled for `command/run_vscode_command`.

## Quick Start

1. Start bridge server:

```powershell
$env:BRIDGE_TOKEN="dev-bridge-token"
node local-ide-bridge/bridge-server.mjs
```

2. Load extension in Cursor/VS Code:

- Open folder `local-ide-bridge/cursor-local-bridge-extension` as an extension project.
- Run extension host (`F5`) or package/install it.
- In IDE settings, set:
  - `localBridge.baseUrl` = `http://127.0.0.1:8765`
  - `localBridge.token` = same as `BRIDGE_TOKEN`
- Run command: `Local Bridge: Start`.

3. Send commands from controller side:

```powershell
$env:BRIDGE_TOKEN="dev-bridge-token"
node scripts/bridge-send.mjs command/open_file "{\"path\":\"src/main.js\",\"line\":0,\"column\":0}"
node scripts/bridge-send.mjs command/read_file "{\"path\":\"src/main.js\",\"maxChars\":500}"
node scripts/bridge-send.mjs command/apply_edit "{\"path\":\"src/main.js\",\"rangeStart\":{\"line\":0,\"character\":0},\"rangeEnd\":{\"line\":0,\"character\":0},\"text\":\"// bridge test\\n\"}"
```

## Protocol Summary

- Register client: `POST /register` `{ role, clientId? }`
- Send message: `POST /send` `{ fromClientId, toRole|toClientId, requestId?, type, payload }`
- Poll inbox: `GET /poll?clientId=...&timeoutMs=...`
- Reply: `POST /reply` `{ fromClientId, toClientId, requestId, type, ok, payload }`
- Health: `GET /health`

Command types currently handled by IDE extension:

- `command/open_file`
- `command/read_file`
- `command/apply_edit`
- `command/run_vscode_command`
- `command/list_commands`
- `command/chat_send`
