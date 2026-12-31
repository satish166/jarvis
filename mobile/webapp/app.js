/* J.A.R.V.I.S Mobile Obsidian Aurora Glass HUD Controller */
(() => {
  const qs = (sel) => document.querySelector(sel);
  const qsa = (sel) => Array.from(document.querySelectorAll(sel));

  const STORAGE_TOKEN = 'jarvis_mobile_token';
  const state = {
    token: new URLSearchParams(location.search).get('token') || localStorage.getItem(STORAGE_TOKEN) || '',
    wsPort: null,
    ws: null,
    coreState: 'IDLE',
    combatCore: false,
    speakEnabled: true,
    handsFree: true,
    phase: 0,
    pulse: 0,
    waveEnergy: 0.18,
    recognizing: false,
    autoFollowUpArmed: false,
    bridge: null,
    apps: [],
    pendingActions: [],
  };

  if (new URLSearchParams(location.search).get('token')) {
    localStorage.setItem(STORAGE_TOKEN, state.token);
  }

  if ('serviceWorker' in navigator && location.protocol.startsWith('http')) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }

  const isStandaloneApk = () =>
    Boolean(
      window.JarvisAndroid &&
      typeof window.JarvisAndroid.isStandaloneMode === 'function' &&
      window.JarvisAndroid.isStandaloneMode()
    ) || location.protocol === 'file:';

  const localPendingCalls = new Map();
  let localCallSeq = 0;

  window.__jarvisLocalApiResult = (reqId, jsonStr) => {
    const resolver = localPendingCalls.get(reqId);
    if (!resolver) return;
    localPendingCalls.delete(reqId);
    try {
      resolver.resolve(JSON.parse(jsonStr));
    } catch (err) {
      resolver.reject(err);
    }
  };

  /* ---------------- Liquid Plasma Iris Canvas Core ---------------- */
  const coreCanvas = qs('#core-canvas');
  const coreCtx = coreCanvas.getContext('2d');
  const waveCanvas = qs('#wave-canvas');
  const waveCtx = waveCanvas.getContext('2d');

  function corePalette() {
    if (state.combatCore) {
      return { primary: '#FF2A4D', secondary: '#FF6B00', glow: 'rgba(255,42,77,0.34)' };
    }
    if (state.coreState === 'LISTENING') {
      return { primary: '#38F8D4', secondary: '#22E6FF', glow: 'rgba(56,248,212,0.28)' };
    }
    if (state.coreState === 'THINKING') {
      return { primary: '#A855F7', secondary: '#38BDF8', glow: 'rgba(168,85,247,0.28)' };
    }
    if (state.coreState === 'SPEAKING') {
      return { primary: '#22E6FF', secondary: '#60A5FA', glow: 'rgba(34,230,255,0.32)' };
    }
    return { primary: '#22E6FF', secondary: '#3B82F6', glow: 'rgba(34,230,255,0.24)' };
  }

  function drawArcComet(ctx, cx, cy, r, startRad, spanRad, width, colorA, colorB) {
    ctx.save();
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(cx, cy, r, startRad, startRad + spanRad, spanRad < 0);
    ctx.strokeStyle = colorB;
    ctx.globalAlpha = 0.25;
    ctx.lineWidth = width + 5;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(cx, cy, r, startRad, startRad + spanRad, spanRad < 0);
    ctx.strokeStyle = colorA;
    ctx.globalAlpha = 0.92;
    ctx.lineWidth = width;
    ctx.stroke();

    const tipX = cx + Math.cos(startRad) * r;
    const tipY = cy + Math.sin(startRad) * r;
    const dot = ctx.createRadialGradient(tipX, tipY, 0, tipX, tipY, width * 2.2);
    dot.addColorAt?.(0, '#FFFFFF');
    dot.addColorStop(0, '#F5FBFF');
    dot.addColorStop(0.45, colorA);
    dot.addColorStop(1, 'transparent');
    ctx.fillStyle = dot;
    ctx.globalAlpha = 1;
    ctx.beginPath();
    ctx.arc(tipX, tipY, width * 2.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function renderFrame() {
    const speed = state.coreState === 'THINKING' ? 0.055 : state.coreState === 'LISTENING' || state.coreState === 'SPEAKING' ? 0.036 : 0.018;
    state.phase += speed;
    state.pulse += 0.04;

    const w = coreCanvas.width;
    const h = coreCanvas.height;
    const cx = w / 2;
    const cy = h / 2;
    const outerR = Math.min(w, h) * 0.44;
    const pal = corePalette();

    coreCtx.clearRect(0, 0, w, h);

    // Ambient plasma glow strictly around center orb
    const halo = coreCtx.createRadialGradient(cx, cy, 4, cx, cy, outerR * 1.15);
    halo.addColorStop(0, pal.glow);
    halo.addColorStop(1, 'transparent');
    coreCtx.fillStyle = halo;
    coreCtx.beginPath();
    coreCtx.arc(cx, cy, outerR * 1.15, 0, Math.PI * 2);
    coreCtx.fill();

    // Precision bezel ring
    coreCtx.strokeStyle = 'rgba(130, 210, 255, 0.16)';
    coreCtx.lineWidth = 1;
    coreCtx.beginPath();
    coreCtx.arc(cx, cy, outerR * 0.94, 0, Math.PI * 2);
    coreCtx.stroke();

    // Outward sonar ripple when active
    if (state.coreState !== 'IDLE') {
      const prog = (state.phase * 0.25) % 1;
      coreCtx.save();
      coreCtx.strokeStyle = pal.primary;
      coreCtx.globalAlpha = Math.max(0, 0.45 * (1 - prog));
      coreCtx.lineWidth = 1.4;
      coreCtx.beginPath();
      coreCtx.arc(cx, cy, outerR * (0.58 + prog * 0.44), 0, Math.PI * 2);
      coreCtx.stroke();
      coreCtx.restore();
    }

    // 3 orbiting plasma comet arcs
    drawArcComet(coreCtx, cx, cy, outerR * 0.83, state.phase, 2.1, 3.2, pal.primary, pal.secondary);
    drawArcComet(coreCtx, cx, cy, outerR * 0.72, -state.phase * 1.3 + 2.2, -2.3, 2.6, pal.secondary, pal.primary);
    drawArcComet(coreCtx, cx, cy, outerR * 0.61, state.phase * 1.8 + 4.1, 1.7, 2.1, pal.primary, pal.secondary);

    // 3D Fresnel glass core
    const lensR = outerR * (0.48 + 0.014 * Math.sin(state.pulse));
    const lens = coreCtx.createRadialGradient(cx - lensR * 0.25, cy - lensR * 0.28, 2, cx, cy, lensR * 1.1);
    lens.addColorStop(0, pal.glow);
    lens.addColorStop(0.55, 'rgba(8, 15, 30, 0.92)');
    lens.addColorStop(1, 'rgba(5, 9, 18, 0.96)');
    coreCtx.fillStyle = lens;
    coreCtx.strokeStyle = pal.primary;
    coreCtx.lineWidth = 1.4;
    coreCtx.beginPath();
    coreCtx.arc(cx, cy, lensR, 0, Math.PI * 2);
    coreCtx.fill();
    coreCtx.stroke();

    // Wordmark & State Capsule
    coreCtx.fillStyle = '#F4FAFF';
    coreCtx.font = '700 15px Inter, system-ui, sans-serif';
    coreCtx.textAlign = 'center';
    coreCtx.textBaseline = 'middle';
    coreCtx.fillText('J A R V I S', cx, cy - 8);

    const pillTxt = state.combatCore && state.coreState === 'IDLE' ? 'COMBAT ACTIVE' : state.coreState;
    coreCtx.fillStyle = pal.primary;
    coreCtx.font = '700 9px monospace';
    coreCtx.fillText(pillTxt, cx, cy + 13);

    // Waveform (keeps cyan workspace hue unless listening/thinking)
    const ww = waveCanvas.width;
    const wh = waveCanvas.height;
    const wcy = wh / 2;
    const targetE = state.coreState === 'SPEAKING' ? 0.85 : state.coreState === 'LISTENING' ? 0.68 : state.coreState === 'THINKING' ? 0.45 : 0.16;
    state.waveEnergy += (targetE - state.waveEnergy) * 0.14;
    waveCtx.clearRect(0, 0, ww, wh);
    const margin = ww * 0.08;
    const span = ww - margin * 2;

    waveCtx.beginPath();
    for (let i = 0; i <= 72; i++) {
      const t = i / 72;
      const x = margin + t * span;
      const env = Math.pow(Math.sin(t * Math.PI), 1.3);
      const y = wcy - Math.abs(Math.sin(t * 14 + state.phase * 3.5) * (wh * 0.36) * state.waveEnergy * env);
      if (i === 0) waveCtx.moveTo(x, y);
      else waveCtx.lineTo(x, y);
    }
    for (let i = 72; i >= 0; i--) {
      const t = i / 72;
      const x = margin + t * span;
      const env = Math.pow(Math.sin(t * Math.PI), 1.3);
      const y = wcy + Math.abs(Math.sin(t * 14 + state.phase * 3.5) * (wh * 0.36) * state.waveEnergy * env);
      waveCtx.lineTo(x, y);
    }
    waveCtx.closePath();
    waveCtx.fillStyle = 'rgba(34, 230, 255, 0.22)';
    waveCtx.fill();
    waveCtx.strokeStyle = '#22E6FF';
    waveCtx.lineWidth = 1.2;
    waveCtx.stroke();

    requestAnimationFrame(renderFrame);
  }
  requestAnimationFrame(renderFrame);

  /* ---------------- API Helpers (Standalone Native APK OR Remote HTTP Bridge) ---------------- */
  async function api(path, method = 'GET', body = null) {
    if (isStandaloneApk() && window.JarvisAndroid && typeof window.JarvisAndroid.callLocalApiAsync === 'function') {
      const reqId = `loc_${++localCallSeq}`;
      return new Promise((resolve, reject) => {
        localPendingCalls.set(reqId, { resolve, reject });
        window.JarvisAndroid.callLocalApiAsync(reqId, path, body ? JSON.stringify(body) : '{}');
        setTimeout(() => {
          if (localPendingCalls.has(reqId)) {
            localPendingCalls.delete(reqId);
            reject(new Error('Local Android API timeout'));
          }
        }, 30000);
      });
    }

    const opts = {
      method,
      headers: { Authorization: `Bearer ${state.token}` },
    };
    if (body !== null) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    if (resp.status === 401) {
      qs('#pair-overlay').classList.remove('hidden');
      throw new Error('Unauthorized');
    }
    return resp.json();
  }

  function addChatMessage(role, text, meta = '') {
    const box = qs('#chat-stream');
    const card = document.createElement('div');
    card.className = `msg-card ${role}`;
    const metaEl = document.createElement('div');
    metaEl.className = 'msg-meta';
    metaEl.textContent = `${role.toUpperCase()}${meta ? ` • ${meta}` : ''}`;
    const bodyEl = document.createElement('div');
    bodyEl.textContent = text;
    card.appendChild(metaEl);
    card.appendChild(bodyEl);
    box.appendChild(card);
    box.scrollTop = box.scrollHeight;
  }

  let ttsDoneCallback = null;
  let activeAudioEl = null;
  let speechSeqId = 0;

  function stopAudioPlayback() {
    speechSeqId += 1;
    if (activeAudioEl) {
      try {
        activeAudioEl.pause();
        activeAudioEl.src = '';
      } catch (_) {}
      activeAudioEl = null;
    }
    try { window.speechSynthesis?.cancel(); } catch (_) {}
  }

  function splitSpeechClauses(text) {
    const clean = String(text || '').replace(/\s+/g, ' ').trim();
    if (!clean) return [];
    const parts = clean.split(/(?<=[.!?।])\s+/).filter(Boolean);
    const merged = [];
    for (const part of parts) {
      if (merged.length && merged[merged.length - 1].length < 22) {
        merged[merged.length - 1] += ' ' + part;
      } else {
        merged.push(part);
      }
    }
    return merged.length ? merged : [clean];
  }

  async function playServerJarvisAudio(text, seqId, done) {
    const clauses = splitSpeechClauses(text);
    const makeUrl = (chunk) => `/api/tts?text=${encodeURIComponent(chunk)}&token=${encodeURIComponent(state.token)}`;

    try {
      let nextBlobPromise = clauses.length ? fetch(makeUrl(clauses[0])).then((r) => (r.ok ? r.blob() : null)) : null;
      for (let i = 0; i < clauses.length; i++) {
        if (seqId !== speechSeqId) return;
        const blob = await nextBlobPromise;
        if (seqId !== speechSeqId || !blob || !blob.size) {
          throw new Error('TTS stream failed');
        }
        if (i + 1 < clauses.length) {
          nextBlobPromise = fetch(makeUrl(clauses[i + 1])).then((r) => (r.ok ? r.blob() : null));
        }
        const objUrl = URL.createObjectURL(blob);
        state.coreState = 'SPEAKING';
        await new Promise((resolve) => {
          const audio = new Audio(objUrl);
          activeAudioEl = audio;
          audio.onended = () => {
            URL.revokeObjectURL(objUrl);
            if (activeAudioEl === audio) activeAudioEl = null;
            resolve();
          };
          audio.onerror = () => {
            URL.revokeObjectURL(objUrl);
            if (activeAudioEl === audio) activeAudioEl = null;
            resolve();
          };
          audio.play().catch(() => {
            URL.revokeObjectURL(objUrl);
            resolve();
          });
        });
      }
      done();
    } catch (_) {
      throw new Error('Server TTS fallback');
    }
  }

  function speakText(text, onDone = null) {
    stopAudioPlayback();
    const seqId = speechSeqId;
    let finished = false;
    const done = () => {
      if (finished || seqId !== speechSeqId) return;
      finished = true;
      ttsDoneCallback = null;
      if (!state.recognizing && state.coreState === 'SPEAKING') state.coreState = 'IDLE';
      if (typeof onDone === 'function') onDone();
    };

    if (!state.speakEnabled || !text) {
      setTimeout(done, 120);
      return;
    }

    // Stream neural Kokoro MCU JARVIS audio from server when connected to PC/Bridge
    if (!isStandaloneApk() && state.token) {
      playServerJarvisAudio(text, seqId, done).catch(() => {
        speakLocalFallback(text, done);
      });
      return;
    }

    speakLocalFallback(text, done);
  }

  function speakLocalFallback(text, done) {
    // Use native Android TextToSpeech inside APK WebView for guaranteed hands-free callback
    if (window.JarvisAndroid && typeof window.JarvisAndroid.speak === 'function') {
      ttsDoneCallback = done;
      state.coreState = 'SPEAKING';
      try {
        window.JarvisAndroid.speak(text, qs('#voice-lang').value || 'en-IN');
        setTimeout(done, Math.min(11000, Math.max(1500, text.length * 75)));
        return;
      } catch (_) {}
    }

    if (!('speechSynthesis' in window)) {
      setTimeout(done, 140);
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(text);
      const voices = window.speechSynthesis.getVoices?.() || [];
      const gbMale = voices.find((v) => /en[-_]GB/i.test(v.lang) && /(ryan|george|daniel|thomas|male)/i.test(v.name));
      if (gbMale) utt.voice = gbMale;
      utt.lang = gbMale ? gbMale.lang : (qs('#voice-lang').value || 'en-GB');
      utt.pitch = 0.90;
      utt.rate = 1.04;
      const fallbackTimer = setTimeout(done, Math.min(9500, Math.max(1200, text.length * 72)));
      utt.onstart = () => { state.coreState = 'SPEAKING'; };
      utt.onend = () => {
        clearTimeout(fallbackTimer);
        done();
      };
      utt.onerror = () => {
        clearTimeout(fallbackTimer);
        done();
      };
      window.speechSynthesis.speak(utt);
    } catch (_) {
      setTimeout(done, 140);
    }
  }

  window.__jarvisTtsDone = () => {
    if (typeof ttsDoneCallback === 'function') ttsDoneCallback();
  };

  window.__jarvisWakeCommand = (spokenText, isWakeOnly) => {
    if (spokenText && spokenText.trim()) {
      sendCommand(spokenText.trim(), true);
    } else if (isWakeOnly) {
      speakText('Yes sir, boliye?', () => startListening({ autoFollowUp: true }));
    }
  };

  window.__jarvisVoiceResult = (spokenText) => {
    state.recognizing = false;
    state.autoFollowUpArmed = false;
    qs('#mic-btn').classList.remove('listening');
    if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
    qs('#voice-status').textContent = state.handsFree
      ? 'Hands-free ON • Tap mic & speak English / Hinglish'
      : 'Tap mic & speak English / Hinglish / Hindi';
    if (spokenText && spokenText.trim()) {
      sendCommand(spokenText.trim(), true);
    }
  };

  window.__jarvisVoiceError = () => {
    state.recognizing = false;
    state.autoFollowUpArmed = false;
    qs('#mic-btn').classList.remove('listening');
    if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
  };

  function applyThemeState(combatCore) {
    state.combatCore = Boolean(combatCore);
    document.body.classList.toggle('combat-core', state.combatCore);
    const btn = qs('#combat-btn');
    btn.classList.toggle('active', state.combatCore);
    btn.textContent = state.combatCore ? '⚡ NORMAL' : '⚡ COMBAT';
  }

  function renderConfirmTray() {
    const tray = qs('#confirm-tray');
    tray.innerHTML = '';
    if (!state.pendingActions.length) {
      tray.classList.add('hidden');
      return;
    }
    tray.classList.remove('hidden');
    for (const act of state.pendingActions) {
      const card = document.createElement('div');
      card.className = 'confirm-card';
      card.innerHTML = `
        <div class="confirm-top">
          <span class="confirm-title">${act.title}</span>
          <span class="pill">${act.app_name}</span>
        </div>
        <div class="confirm-target">Target: ${act.target || 'Active Screen'}</div>
        <textarea class="confirm-edit" rows="2"></textarea>
        <div class="confirm-btns">
          <button class="btn-confirm" type="button">✓ CONFIRM & EXECUTE ON PHONE</button>
          <button class="btn-cancel" type="button">✕ CANCEL</button>
        </div>
      `;
      const editBox = card.querySelector('.confirm-edit');
      editBox.value = act.payload_text || act.summary || '';
      card.querySelector('.btn-confirm').addEventListener('click', async () => {
        const res = await api('/api/confirm', 'POST', {
          action_id: act.action_id,
          payload_text: editBox.value,
        });
        state.pendingActions = state.pendingActions.filter((p) => p.action_id !== act.action_id);
        renderConfirmTray();
        if (res.reply) {
          addChatMessage('assistant', res.reply, res.ok ? 'EXECUTED' : 'BRIDGE STANDBY');
          speakText(res.reply);
        }
      });
      card.querySelector('.btn-cancel').addEventListener('click', async () => {
        const res = await api('/api/cancel', 'POST', { action_id: act.action_id });
        state.pendingActions = state.pendingActions.filter((p) => p.action_id !== act.action_id);
        renderConfirmTray();
        if (res.reply) addChatMessage('assistant', res.reply, 'CANCELLED');
      });
      tray.appendChild(card);
    }
  }

  function renderBridge(bridge) {
    if (!bridge) return;
    state.bridge = bridge;
    applyThemeState(bridge.combat_core);
    state.pendingActions = bridge.pending_actions || [];
    renderConfirmTray();

    qs('#model-badge').textContent = `${(bridge.ai_provider || 'AI').toUpperCase()} • ${bridge.ai_model || 'READY'}`;
    const pill = qs('#bridge-pill');
    const linkBadge = qs('#link-mode-badge');
    if (bridge.mode === 'accessibility_apk') {
      pill.textContent = '● APK LIVE';
      pill.className = 'pill pill-ok';
      linkBadge.textContent = 'APK ACCESSIBILITY LIVE';
    } else if (bridge.mode === 'adb') {
      pill.textContent = '● ADB LIVE';
      pill.className = 'pill pill-ok';
      linkBadge.textContent = 'ADB BRIDGE LIVE';
    } else {
      pill.textContent = '● STANDBY';
      pill.className = 'pill pill-warn';
      linkBadge.textContent = 'STANDBY';
    }

    const details = qs('#bridge-details');
    const apkCount = (bridge.android_devices || []).length;
    const adbCount = (bridge.adb_devices || []).length;
    details.innerHTML = `
      <div>Android Companion APK: <strong>${apkCount ? bridge.android_devices[0].device_name : 'Not Connected'}</strong></div>
      <div>Accessibility Permission: <strong>${apkCount && bridge.android_devices[0].accessibility_enabled ? 'ENABLED' : 'Needs Enable on Phone'}</strong></div>
      <div>ADB Devices Online: <strong>${adbCount}</strong> ${bridge.adb_available ? '(adb ready)' : '(adb not installed on PC)'}</div>
    `;

    renderScreenNodes(bridge.latest_screen_nodes || []);
  }

  function renderAppsGrid(apps) {
    const grid = qs('#apps-grid');
    grid.innerHTML = '';
    for (const app of apps.slice(0, 12)) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'app-tile';
      btn.textContent = app.name;
      btn.addEventListener('click', async () => {
        const res = await api('/api/app/launch', 'POST', { app: app.package });
        addChatMessage('assistant', res.message || `Launch ${app.name}`, res.ok ? 'APP LAUNCHED' : 'BRIDGE STANDBY');
      });
      grid.appendChild(btn);
    }
  }

  function renderScreenNodes(nodes) {
    const box = qs('#screen-nodes-list');
    box.innerHTML = '';
    if (!nodes.length) {
      box.innerHTML = '<p class="muted-note">Tap SCAN SCREEN when phone is bridged to inspect visible buttons & text fields.</p>';
      return;
    }
    for (const node of nodes.slice(0, 28)) {
      const label = node.text || node.content_desc || node.resource_id;
      if (!label) continue;
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'node-chip';
      chip.textContent = label.slice(0, 26);
      chip.addEventListener('click', () => sendCommand(`tap ${label}`));
      box.appendChild(chip);
    }
  }

  async function sendCommand(rawText, fromVoice = false) {
    const text = rawText.trim();
    if (!text) return;
    addChatMessage('user', text);
    state.coreState = 'THINKING';
    try {
      const res = await api('/api/chat', 'POST', { text });
      if (typeof res.combat_core === 'boolean') applyThemeState(res.combat_core);
      if (Array.isArray(res.pending_actions)) {
        state.pendingActions = res.pending_actions;
        renderConfirmTray();
      }
      const needsConfirmFollowUp = Boolean(
        res.await_voice_confirm || (res.pending_actions && res.pending_actions.length)
      );
      if (res.reply) {
        addChatMessage('assistant', res.reply, res.provider ? `${res.provider.toUpperCase()}` : 'JARVIS');
        speakText(res.reply, () => {
          if (needsConfirmFollowUp && (fromVoice || state.handsFree)) {
            startListening({ autoFollowUp: true });
          }
        });
      } else if (needsConfirmFollowUp && (fromVoice || state.handsFree)) {
        startListening({ autoFollowUp: true });
      }
    } catch (err) {
      addChatMessage('assistant', 'Connection check needed — verify pairing token or server status.', 'ERROR');
    } finally {
      if (!state.recognizing && state.coreState === 'THINKING') state.coreState = 'IDLE';
    }
  }

  function connectWebSocket() {
    if (!state.wsPort || !state.token) return;
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(`${proto}://${location.hostname}:${state.wsPort}/ws/client?token=${encodeURIComponent(state.token)}`);
    state.ws = ws;
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'bridge_status') renderBridge(msg);
        else if (msg.type === 'theme_change') applyThemeState(msg.combat_core);
        else if (msg.type === 'state_change' && msg.state) state.coreState = msg.state;
        else if (msg.type === 'action_pending' && msg.plan) {
          if (!state.pendingActions.some((p) => p.action_id === msg.plan.action_id)) {
            state.pendingActions.push(msg.plan);
            renderConfirmTray();
          }
        } else if (msg.type === 'screen_nodes') renderScreenNodes(msg.nodes || []);
      } catch (_) {}
    };
  }

  async function bootstrap() {
    const standalone = isStandaloneApk();
    if (!standalone && !state.token) {
      qs('#pair-overlay').classList.remove('hidden');
      return;
    }
    try {
      const data = await api('/api/bootstrap');
      qs('#pair-overlay').classList.add('hidden');
      state.wsPort = data.ws_port;

      const keyBox = qs('#device-key-box');
      if (keyBox) {
        keyBox.classList.toggle('hidden', !standalone);
      }
      const dlBtn = qs('#apk-download-btn');
      if (dlBtn) {
        if (standalone) {
          dlBtn.classList.add('hidden');
        } else {
          dlBtn.classList.remove('hidden');
          dlBtn.href = `/download/jarvis-phone-agent.apk?token=${encodeURIComponent(state.token)}`;
          dlBtn.textContent = data.apk_ready
            ? '⬇ INSTALL JARVIS ANDROID APK'
            : '⬇ APK DOWNLOAD (BUILD REQUIRED)';
        }
      }
      const unpairBtn = qs('#unpair-btn');
      if (unpairBtn && standalone) {
        unpairBtn.classList.add('hidden');
      }
      renderBridge(data.bridge);
      renderAppsGrid(data.apps || []);
      if ((data.messages || []).length === 0) {
        addChatMessage(
          'assistant',
          standalone
            ? 'JARVIS Standalone Phone Agent ready. Enable ACC & OVERLAY permissions at top bar to control all apps & wake on "Hey Jarvis".'
            : 'JARVIS Mobile Agent online, Sir. WhatsApp, Instagram, LinkedIn ya koi bhi app command karein.',
          'READY'
        );
      } else {
        for (const m of data.messages) addChatMessage(m.role, m.text, m.meta);
      }
      if (!standalone) connectWebSocket();
    } catch (_) {}
  }

  const saveKeyBtn = qs('#save-device-key-btn');
  if (saveKeyBtn) {
    saveKeyBtn.addEventListener('click', async () => {
      const k = qs('#device-gemini-key').value.trim();
      const res = await api('/api/device_gemini_key', 'POST', { api_key: k });
      qs('#device-key-msg').textContent = res.has_key
        ? 'Gemini key saved privately on this device.'
        : 'Device Gemini key cleared.';
      if (res.bridge) renderBridge(res.bridge);
    });
  }

  /* ---------------- Event Bindings ---------------- */
  qsa('.nav-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      qsa('.nav-tab').forEach((b) => b.classList.remove('active'));
      qsa('.tab-view').forEach((v) => v.classList.remove('active'));
      btn.classList.add('active');
      qs(`#tab-${btn.dataset.tab}`).classList.add('active');
    });
  });

  qs('#cmd-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const inp = qs('#cmd-input');
    const txt = inp.value;
    inp.value = '';
    sendCommand(txt);
  });

  qsa('.qchip').forEach((chip) => {
    chip.addEventListener('click', () => {
      if (chip.dataset.send) sendCommand(chip.dataset.send);
      else if (chip.dataset.fill) {
        qs('#cmd-input').value = chip.dataset.fill;
        qs('#cmd-input').focus();
      }
    });
  });

  qs('#handsfree-btn').addEventListener('click', () => {
    state.handsFree = !state.handsFree;
    qs('#handsfree-btn').classList.toggle('active', state.handsFree);
    qs('#handsfree-btn').textContent = state.handsFree ? 'AUTO' : 'MANUAL';
    qs('#voice-status').textContent = state.handsFree
      ? 'Hands-free auto-confirm armed (say Yes bhejdo / Naa)'
      : 'Manual mic mode: tap mic for each command';
  });

  qs('#combat-btn').addEventListener('click', async () => {
    const next = !state.combatCore;
    applyThemeState(next);
    try { await api('/api/theme', 'POST', { combat_core: next }); } catch (_) {}
  });

  qs('#speak-toggle-btn').addEventListener('click', () => {
    state.speakEnabled = !state.speakEnabled;
    qs('#speak-toggle-btn').textContent = state.speakEnabled ? '🔊' : '🔇';
    if (!state.speakEnabled) stopAudioPlayback();
  });

  qs('#composer-stage-btn').addEventListener('click', () => {
    const kind = qs('#composer-type').value;
    const tgt = qs('#composer-target').value.trim();
    const txt = qs('#composer-text').value.trim();
    if (!txt) return;
    let prompt = '';
    if (kind === 'whatsapp') prompt = `${tgt || 'Contact'} ko whatsapp par msg krdo ${txt}`;
    else if (kind === 'insta_comment') prompt = `instagram reel pe comment kro ${txt}`;
    else if (kind === 'insta_post') prompt = `instagram pr post krdo ${txt}`;
    else if (kind === 'linkedin_post') prompt = `linkedin pr post krdo ${txt}`;
    else prompt = `linkedin profile update krni h ${tgt || 'Headline'} ${txt}`;
    qs('.nav-tab[data-tab="core"]').click();
    sendCommand(prompt);
  });

  qs('#custom-app-btn').addEventListener('click', async () => {
    const val = qs('#custom-app-input').value.trim();
    if (!val) return;
    const res = await api('/api/app/launch', 'POST', { app: val });
    addChatMessage('assistant', res.message || `Launch ${val}`, res.ok ? 'APP LAUNCHED' : 'BRIDGE STANDBY');
  });

  qs('#refresh-screen-btn').addEventListener('click', async () => {
    const res = await api('/api/screen/refresh', 'POST', {});
    renderScreenNodes(res.nodes || []);
  });

  qsa('.nav-cmd').forEach((btn) => {
    btn.addEventListener('click', () => sendCommand(btn.dataset.cmd));
  });

  qs('#adb-connect-btn').addEventListener('click', async () => {
    const endpoint = qs('#adb-endpoint').value.trim();
    const res = await api('/api/adb/connect', 'POST', { endpoint });
    qs('#adb-msg').textContent = res.message || '';
    if (res.bridge) renderBridge(res.bridge);
  });

  qs('#pair-submit-btn').addEventListener('click', async () => {
    const pin = qs('#pin-input').value.trim();
    qs('#pair-error').textContent = '';
    const resp = await fetch('/api/pair', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pin }),
    });
    const data = await resp.json();
    if (resp.ok && data.token) {
      state.token = data.token;
      localStorage.setItem(STORAGE_TOKEN, data.token);
      bootstrap();
    } else {
      qs('#pair-error').textContent = data.error || 'Invalid PIN';
    }
  });

  qs('#unpair-btn').addEventListener('click', () => {
    localStorage.removeItem(STORAGE_TOKEN);
    state.token = '';
    qs('#pair-overlay').classList.remove('hidden');
  });

  // Native Android SpeechRecognizer inside APK WebView, with Web Speech API fallback in Chrome
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  let recognizer = null;

  function startListening({ autoFollowUp = false } = {}) {
    if (state.recognizing) return;

    if (window.JarvisAndroid && typeof window.JarvisAndroid.startVoiceInput === 'function') {
      state.recognizing = true;
      state.autoFollowUpArmed = autoFollowUp;
      state.coreState = 'LISTENING';
      qs('#mic-btn').classList.add('listening');
      qs('#voice-status').textContent = autoFollowUp
        ? "Hands-free listening: say 'Yes bhejdo' or 'Naa cancel'..."
        : 'Listening... speak your phone command';
      try {
        window.JarvisAndroid.startVoiceInput(qs('#voice-lang').value || 'en-IN');
        return;
      } catch (_) {
        state.recognizing = false;
      }
    }

    if (!SpeechRec) {
      if (!autoFollowUp) {
        qs('#voice-status').textContent = 'Speech API unavailable here; install JARVIS APK or use Chrome';
      }
      return;
    }
    try {
      recognizer = new SpeechRec();
      recognizer.lang = qs('#voice-lang').value || 'en-IN';
      recognizer.interimResults = false;
      state.recognizing = true;
      state.autoFollowUpArmed = autoFollowUp;
      state.coreState = 'LISTENING';
      qs('#mic-btn').classList.add('listening');
      qs('#voice-status').textContent = autoFollowUp
        ? "Hands-free listening: say 'Yes bhejdo' or 'Naa cancel'..."
        : 'Listening... speak your phone command';
      recognizer.onresult = (event) => {
        const spoken = event.results?.[0]?.[0]?.transcript || '';
        if (spoken) sendCommand(spoken, true);
      };
      recognizer.onend = () => {
        state.recognizing = false;
        state.autoFollowUpArmed = false;
        qs('#mic-btn').classList.remove('listening');
        if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
        qs('#voice-status').textContent = state.handsFree
          ? 'Hands-free ON • Tap mic & speak English / Hinglish'
          : 'Tap mic & speak English / Hinglish / Hindi';
      };
      recognizer.onerror = () => {
        state.recognizing = false;
        state.autoFollowUpArmed = false;
        qs('#mic-btn').classList.remove('listening');
        if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
      };
      recognizer.start();
    } catch (_) {
      state.recognizing = false;
      if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
    }
  }

  qs('#mic-btn').addEventListener('click', () => {
    if (state.recognizing && recognizer) {
      recognizer.stop();
      return;
    }
    startListening({ autoFollowUp: false });
  });

  bootstrap();
})();
