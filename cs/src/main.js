// src/main.js - 桥接消息接收端
let isRunning = false;
let clientId = null;

const ui = {
  status: document.getElementById('bridge-status'),
  messages: document.getElementById('messages'),
  btn: document.getElementById('connect-btn'),
  server: document.getElementById('server-url'),
  token: document.getElementById('auth-token')
};

function log(msg, type = 'info') {
  const div = document.createElement('div');
  div.className = `message ${type}`;
  div.innerText = `[${new Date().toLocaleTimeString()}] ${msg}`;
  ui.messages.appendChild(div);
  ui.messages.scrollTop = ui.messages.scrollHeight;
}

async function connect() {
  if (isRunning) return stop();
  
  const url = ui.server.value || 'http://127.0.0.1:8765';
  const token = ui.token.value || 'dev-bridge-token';

  try {
    log('正在注册...', 'info');
    // 1. 注册获取 ID
    const res = await fetch(`${url}/register`, {
      method: 'POST',
      headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: 'web-viewer' })
    });
    
    if (!res.ok) throw new Error('注册失败');
    const data = await res.json();
    clientId = data.clientId;
    
    log(`✅ 已连接 (ID: ${clientId})`, 'success');
    ui.status.innerText = '🟢 在线监听中...';
    ui.status.className = 'status connected';
    ui.btn.innerText = '断开连接';
    isRunning = true;
    
    // 2. 开始轮询消息
    pollLoop(url, token);
    
  } catch (e) {
    log(`❌ 错误: ${e.message}`, 'error');
  }
}

async function pollLoop(url, token) {
  while (isRunning) {
    try {
      const res = await fetch(`${url}/poll?clientId=${clientId}&timeoutMs=5000`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      
      if (res.ok) {
        const data = await res.json();
        if (data.messages && data.messages.length > 0) {
          data.messages.forEach(m => {
            log(`📩 来自 [${m.from}]: ${JSON.stringify(m.payload)}`, 'info');
          });
        }
      }
    } catch (e) {
      console.error(e);
    }
    // 简单延时防止死循环刷屏
    await new Promise(r => setTimeout(r, 100)); 
  }
}

function stop() {
  isRunning = false;
  ui.status.innerText = '⚪ 未连接';
  ui.status.className = 'status disconnected';
  ui.btn.innerText = '连接桥接';
  log('已断开', 'warn');
}

// 绑定按钮
if (ui.btn) {
  ui.btn.onclick = connect;
}

log('页面就绪，请点击连接', 'info');