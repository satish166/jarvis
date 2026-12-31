(() => {
  'use strict';

  const qs = (sel, el = document) => el.querySelector(sel);
  const qsa = (sel, el = document) => Array.from(el.querySelectorAll(sel));

  const urlParams = new URLSearchParams(window.location.search);
  const queryToken = (urlParams.get('token') || '').trim();
  if (queryToken) {
    localStorage.setItem('jarvis_mobile_token', queryToken);
  }

  const state = {
    token: queryToken || localStorage.getItem('jarvis_mobile_token') || '',
    wsPort: 0,
    wssPort: 0,
    httpsUrl: '',
    ws: null,
    coreState: 'IDLE',
    combatCore: false,
    voiceEnabled: localStorage.getItem('jarvis_voice_on') !== '0',
    voiceLang: localStorage.getItem('jarvis_voice_lang') || 'en-IN',
    handsFree: localStorage.getItem('jarvis_hands_free') !== '0',
    liveSession: false,
    screenShareOn: false,
    displayStream: null,
    manualScreenImageB64: '',
    micLevel: 0,
    pendingActions: [],
    recognizing: false,
    autoFollowUpArmed: false,
    nativeStatus: {
      is_native: false,
      accessibility: false,
      overlay: false,
      wake_enabled: false,
      wake_running: false,
      bubble_running: false,
      screen_share: false,
      standalone: false,
      server_host: '',
      http_port: 8765,
      has_token: false,
    },
    studio: {
      refFileObj: null,
      targetFileObjs: [],
      refUploadedName: '',
      targetUploadedNames: [],
      blueprint: null,
    },
  };

  /* ---------------- 1. Animated Core & Voice Waveform ---------------- */
  const coreCanvas = qs('#core-canvas');
  const coreCtx = coreCanvas.getContext('2d');
  const waveCanvas = qs('#wave-canvas');
  const waveCtx = waveCanvas.getContext('2d');

  let t = 0;
  function renderLoops() {
    t += 0.032;
    const cs = getComputedStyle(document.body);
    const primary = cs.getPropertyValue('--core-primary').trim() || '#22d3ee';
    const secondary = cs.getPropertyValue('--core-secondary').trim() || '#3b82f6';
    const w = coreCanvas.width;
    const h = coreCanvas.height;
    const cx = w / 2;
    const cy = h / 2;

    coreCtx.clearRect(0, 0, w, h);

    const isBusy = state.coreState === 'LISTENING' || state.coreState === 'THINKING' || state.coreState === 'SPEAKING' || state.liveSession || state.screenShareOn;
    const speedMult = state.coreState === 'THINKING' ? 2.4 : isBusy ? 1.55 : 0.75;
    const pulse = Math.sin(t * 2.2) * (isBusy ? 5.5 : 2.5);

    const grad = coreCtx.createRadialGradient(cx, cy, 8, cx, cy, 108);
    grad.addColorStop(0, state.combatCore ? 'rgba(251,113,133,0.40)' : 'rgba(34,211,238,0.34)');
    grad.addColorStop(0.6, state.combatCore ? 'rgba(239,68,68,0.10)' : 'rgba(59,130,246,0.10)');
    grad.addColorStop(1, 'transparent');
    coreCtx.fillStyle = grad;
    coreCtx.beginPath();
    coreCtx.arc(cx, cy, 108, 0, Math.PI * 2);
    coreCtx.fill();

    coreCtx.strokeStyle = primary;
    coreCtx.lineWidth = 3;
    coreCtx.beginPath();
    coreCtx.arc(cx, cy, 80 + pulse, t * speedMult, t * speedMult + Math.PI * 1.35);
    coreCtx.stroke();

    coreCtx.strokeStyle = secondary;
    coreCtx.lineWidth = 2;
    coreCtx.beginPath();
    coreCtx.arc(cx, cy, 62 - pulse * 0.6, -t * 1.2 * speedMult, -t * 1.2 * speedMult + Math.PI * 1.55);
    coreCtx.stroke();

    coreCtx.strokeStyle = state.screenShareOn ? 'rgba(52, 211, 153, 0.55)' : 'rgba(226, 242, 255, 0.36)';
    coreCtx.lineWidth = 1.4;
    coreCtx.setLineDash([4, 6]);
    coreCtx.beginPath();
    coreCtx.arc(cx, cy, 46, t * 0.6, t * 0.6 + Math.PI * 2);
    coreCtx.stroke();
    coreCtx.setLineDash([]);

    coreCtx.fillStyle = state.combatCore ? 'rgba(251,113,133,0.22)' : 'rgba(34,211,238,0.18)';
    coreCtx.beginPath();
    coreCtx.arc(cx, cy, 31 + pulse * 0.4, 0, Math.PI * 2);
    coreCtx.fill();

    qs('#core-state-lbl').textContent = state.screenShareOn && state.coreState === 'IDLE'
      ? 'SHARE'
      : (state.liveSession && state.coreState === 'IDLE' ? 'LIVE' : state.coreState);

    const ww = waveCanvas.width;
    const wh = waveCanvas.height;
    waveCtx.clearRect(0, 0, ww, wh);
    const bars = 30;
    const barW = ww / bars;
    const amp = state.micLevel > 0.05 ? Math.min(1.0, state.micLevel * 1.15) : (isBusy ? 0.85 : 0.20);
    for (let i = 0; i < bars; i++) {
      const n = (Math.sin(t * 3.8 + i * 0.55) + 1) * 0.5;
      const barH = Math.max(3, (n * wh * 0.78) * amp + 3);
      const x = i * barW + barW * 0.25;
      const y = (wh - barH) / 2;
      waveCtx.fillStyle = state.screenShareOn ? '#34d399' : primary;
      waveCtx.fillRect(x, y, Math.max(2.5, barW * 0.45), barH);
    }

    requestAnimationFrame(renderLoops);
  }
  requestAnimationFrame(renderLoops);

  /* ---------------- 2. API + Standalone Kotlin Bridge ---------------- */
  function isNativeApk() {
    return Boolean(window.JarvisAndroid && typeof window.JarvisAndroid.isNativeApp === 'function');
  }

  function isStandaloneApk() {
    return Boolean(
      isNativeApk() &&
      typeof window.JarvisAndroid.isStandaloneMode === 'function' &&
      window.JarvisAndroid.isStandaloneMode()
    );
  }

  const localPendingCalls = new Map();
  let localCallSeq = 0;

  window.__jarvisLocalApiResult = (reqId, jsonStr) => {
    const entry = localPendingCalls.get(reqId);
    if (!entry) return;
    localPendingCalls.delete(reqId);
    try {
      entry.resolve(JSON.parse(jsonStr));
    } catch (e) {
      entry.reject(e);
    }
  };

  async function api(path, method = 'GET', body = null) {
    if (isStandaloneApk()) {
      return new Promise((resolve, reject) => {
        const reqId = `loc_${++localCallSeq}`;
        localPendingCalls.set(reqId, { resolve, reject });
        window.JarvisAndroid.callLocalApiAsync(reqId, path, JSON.stringify(body || {}));
      });
    }

    const headers = { 'Content-Type': 'application/json' };
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    const res = await fetch(path, {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
    });
    if (res.status === 401) {
      qs('#pair-overlay').classList.remove('hidden');
      throw new Error('Unauthorized');
    }
    return res.json();
  }

  function addChatMessage(role, text, meta = '', actionCmd = '') {
    const feed = qs('#chat-feed');
    const div = document.createElement('div');
    div.className = `msg ${role}`;
    if (meta) {
      const m = document.createElement('div');
      m.className = 'msg-meta';
      m.textContent = meta;
      div.appendChild(m);
    }
    const txt = document.createElement('div');
    txt.textContent = text;
    div.appendChild(txt);
    if (actionCmd) {
      const actBtn = document.createElement('button');
      actBtn.type = 'button';
      actBtn.className = 'node-chip';
      actBtn.style.marginTop = '6px';
      actBtn.textContent = `▶ Run: ${actionCmd}`;
      actBtn.addEventListener('click', () => sendCommand(actionCmd, true));
      div.appendChild(actBtn);
    }
    feed.appendChild(div);
    feed.scrollTop = feed.scrollHeight;
  }

  /* ---------------- 3. Navigation (CORE | STUDIO | SETTINGS) ---------------- */
  function switchTab(tabName) {
    qsa('.nav-tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tabName));
    qsa('.tab-view').forEach((v) => v.classList.toggle('active', v.id === `tab-${tabName}`));
    if (tabName === 'settings') refreshNativeStatus();
  }

  qsa('.nav-tab').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });

  qs('#hdr-settings-btn').addEventListener('click', () => switchTab('settings'));

  /* ---------------- 4. Native Android Status, Live Orb & Screen Share ---------------- */
  function syncLiveButtons() {
    const liveOn = state.liveSession || Boolean(state.nativeStatus.bubble_running);
    const shareOn = state.screenShareOn || Boolean(state.nativeStatus.screen_share);

    const bubbleBtn = qs('#bubble-btn');
    bubbleBtn.classList.toggle('active', liveOn);
    qs('.chip-lbl', bubbleBtn).textContent = liveOn ? 'LIVE ON' : 'LIVE';

    const dockBtn = qs('#live-dock-btn');
    if (dockBtn) {
      dockBtn.classList.toggle('active', liveOn);
      qs('.live-txt', dockBtn).textContent = liveOn ? 'ON' : 'LIVE';
    }

    const shareBtn = qs('#screen-share-btn');
    if (shareBtn) {
      shareBtn.classList.toggle('active', shareOn);
    }
  }

  function applyNativeStatus(rawObj) {
    state.nativeStatus = { ...state.nativeStatus, ...rawObj };
    const ns = state.nativeStatus;
    if (typeof ns.screen_share === 'boolean') state.screenShareOn = ns.screen_share;
    syncLiveButtons();

    const nativeCard = qs('#android-native-card');
    const srvFields = qs('#native-server-fields');
    if (nativeCard) nativeCard.classList.toggle('hidden', !ns.is_native);
    if (srvFields) srvFields.classList.toggle('hidden', !ns.is_native);

    if (ns.is_native) {
      const bBtn = qs('#set-bubble-btn');
      bBtn.textContent = ns.bubble_running ? 'ON' : 'OFF';
      bBtn.classList.toggle('on', Boolean(ns.bubble_running));

      const wBtn = qs('#set-wake-btn');
      wBtn.textContent = ns.wake_enabled ? 'ON' : 'OFF';
      wBtn.classList.toggle('on', Boolean(ns.wake_enabled));

      const accLbl = qs('#set-acc-status');
      accLbl.textContent = ns.accessibility
        ? 'ACTIVE — can view screen, tap, scroll & type inside any app'
        : 'OFF — tap Open to enable JARVIS Accessibility';

      const ovlLbl = qs('#set-ovl-status');
      ovlLbl.textContent = ns.overlay
        ? 'GRANTED — Live Orb stays active over any app'
        : 'OFF — tap Grant so Live Orb stays open over WhatsApp, CapCut & any app';

      const badge = qs('#native-mode-badge');
      badge.textContent = ns.standalone ? 'STANDALONE' : 'PC LINKED';
      badge.classList.toggle('ok', Boolean(ns.accessibility));

      if (ns.server_host && !qs('#srv-host-input').matches(':focus')) {
        qs('#srv-host-input').value = ns.server_host;
      }
      if (ns.http_port && !qs('#srv-port-input').matches(':focus')) {
        qs('#srv-port-input').value = ns.http_port;
      }
    }
  }

  function refreshNativeStatus() {
    if (!isNativeApk() || typeof window.JarvisAndroid.getNativeStatusJson !== 'function') {
      applyNativeStatus({ is_native: false });
      return;
    }
    try {
      const raw = JSON.parse(window.JarvisAndroid.getNativeStatusJson());
      applyNativeStatus(raw);
    } catch (_) {}
  }

  window.__jarvisNativeStatus = (jsonStr) => {
    try {
      applyNativeStatus(JSON.parse(jsonStr));
    } catch (_) {}
  };

  function toggleLiveExperience() {
    if (!isNativeApk() || typeof window.JarvisAndroid.setFloatingBubbleEnabled !== 'function') {
      state.liveSession = !state.liveSession;
      syncLiveButtons();
      if (state.liveSession) {
        addChatMessage('assistant', 'Live Mode ON! Speak continuously & interrupt anytime (install APK from SETTINGS for overlay over other apps).', 'LIVE');
        startListening({ autoFollowUp: true });
      } else {
        stopDirectVoiceEngine();
        updateVoiceHint();
      }
      return;
    }

    refreshNativeStatus();
    if (state.nativeStatus.bubble_running || state.liveSession) {
      state.liveSession = false;
      window.JarvisAndroid.setFloatingBubbleEnabled(false);
      applyNativeStatus({ bubble_running: false, screen_share: false });
      updateVoiceHint();
      return;
    }

    const launched = window.JarvisAndroid.setFloatingBubbleEnabled(true);
    if (launched) {
      state.liveSession = true;
      applyNativeStatus({ bubble_running: true });
      addChatMessage(
        'assistant',
        'JARVIS Live Orb launched! Now open WhatsApp, CapCut, YouTube, or any app — JARVIS stays floating & listening step-by-step.',
        'LIVE ORB'
      );
    } else {
      state.liveSession = true;
      syncLiveButtons();
      addChatMessage(
        'assistant',
        'Allow "Display over other apps" on the screen that just opened — then JARVIS Live Orb will automatically start floating over any app!',
        'PERMISSION'
      );
    }
  }

  let screenPollTimer = null;

  function showScreenShareCard(modeText, opts = {}) {
    const card = qs('#screen-share-card');
    const vidEl = qs('#screen-share-video');
    const imgEl = qs('#screen-share-img');
    const statusTxt = qs('#ss-status-txt');
    const httpsLink = qs('#ss-https-link');
    if (!card) return;
    card.classList.remove('hidden');
    if (statusTxt && modeText) statusTxt.textContent = modeText;

    if (httpsLink) {
      if (!window.isSecureContext && state.httpsUrl) {
        httpsLink.href = state.httpsUrl;
        httpsLink.classList.remove('hidden');
      } else {
        httpsLink.classList.add('hidden');
      }
    }

    if (opts.stream && vidEl) {
      vidEl.srcObject = opts.stream;
      vidEl.classList.remove('hidden');
      if (imgEl) imgEl.classList.add('hidden');
    } else if (opts.imageB64 && imgEl) {
      imgEl.src = opts.imageB64.startsWith('data:') ? opts.imageB64 : `data:image/jpeg;base64,${opts.imageB64}`;
      imgEl.classList.remove('hidden');
      if (vidEl) vidEl.classList.add('hidden');
    }
  }

  function stopScreenShare(silent = false) {
    if (screenPollTimer) {
      clearInterval(screenPollTimer);
      screenPollTimer = null;
    }
    if (state.displayStream) {
      try {
        state.displayStream.getTracks().forEach((tr) => tr.stop());
      } catch (_) {}
      state.displayStream = null;
    }
    state.manualScreenImageB64 = '';
    state.screenShareOn = false;
    const vidEl = qs('#screen-share-video');
    const imgEl = qs('#screen-share-img');
    if (vidEl) {
      vidEl.srcObject = null;
      vidEl.classList.add('hidden');
    }
    if (imgEl) {
      imgEl.src = '';
      imgEl.classList.add('hidden');
    }
    const card = qs('#screen-share-card');
    if (card) card.classList.add('hidden');
    syncLiveButtons();
    if (!silent) updateVoiceHint();
  }

  async function captureBrowserFrameB64() {
    if (state.manualScreenImageB64) return state.manualScreenImageB64;
    if (!state.displayStream) return '';
    try {
      const track = state.displayStream.getVideoTracks()[0];
      if (!track || track.readyState !== 'live') return '';
      const vid = qs('#screen-share-video') || document.createElement('video');
      if (vid.srcObject !== state.displayStream) {
        vid.srcObject = state.displayStream;
        vid.muted = true;
      }
      await vid.play().catch(() => {});
      // Wait cleanly up to 700ms until real video dimensions decode
      for (let i = 0; i < 14 && (!vid.videoWidth || !vid.videoHeight); i++) {
        await new Promise((r) => setTimeout(r, 50));
      }
      if (!vid.videoWidth || !vid.videoHeight) return '';
      const scale = Math.min(1, 720 / Math.max(vid.videoWidth, vid.videoHeight));
      const cw = Math.max(160, Math.round(vid.videoWidth * scale));
      const ch = Math.max(160, Math.round(vid.videoHeight * scale));
      const c = document.createElement('canvas');
      c.width = cw;
      c.height = ch;
      c.getContext('2d').drawImage(vid, 0, 0, cw, ch);
      return c.toDataURL('image/jpeg', 0.72);
    } catch (_) {
      return '';
    }
  }

  async function captureActiveScreenIfAny() {
    if (!state.screenShareOn) return '';
    const localFrame = await captureBrowserFrameB64();
    if (localFrame) return localFrame;
    if (!isStandaloneApk() && state.token) {
      try {
        const live = await api('/api/screen/live_frame');
        if (live && live.image_b64) {
          showScreenShareCard(live.active_app || 'Live Phone Screen', { imageB64: live.image_b64 });
          return live.image_b64;
        }
      } catch (_) {}
    }
    return '';
  }

  async function triggerScreenShareAndSuggest(question = 'What is on screen and what should I do next?') {
    // 1. Inside Android APK -> launch Floating Live Orb WITH Screen Share enabled over ANY phone app!
    if (isNativeApk() && typeof window.JarvisAndroid.startScreenShareLive === 'function') {
      const ok = window.JarvisAndroid.startScreenShareLive();
      if (ok) {
        state.liveSession = true;
        state.screenShareOn = !state.screenShareOn;
        syncLiveButtons();
        const accHint = state.nativeStatus.accessibility
          ? 'Screen Share + Live Orb ON! Open CapCut or any app and ask "Aage kya karu?"'
          : 'Accessibility permission OFF hai — SETTINGS me Accessibility ON karein tab JARVIS screen dekh aur tap kar payega!';
        addChatMessage('assistant', state.screenShareOn ? accHint : 'Screen Share paused.', 'SCREEN SHARE');
      }
      return;
    }

    // 2. Inside Web Browser -> try real getDisplayMedia Screen Capture (Secure Context / Desktop Chrome)
    if (!state.displayStream && navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia) {
      try {
        state.displayStream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
        state.screenShareOn = true;
        showScreenShareCard('Browser Screen Live', { stream: state.displayStream });
        state.displayStream.getVideoTracks()[0].addEventListener('ended', () => stopScreenShare());
        syncLiveButtons();
      } catch (_) {}
    }

    state.coreState = 'THINKING';
    try {
      const b64 = await captureBrowserFrameB64();
      const res = await api('/api/screen/analyze', 'POST', {
        question,
        image_b64: b64,
        active_app: b64 ? 'Shared Screen' : 'Remote Device',
      });
      if (res.image_b64) {
        state.screenShareOn = true;
        syncLiveButtons();
        showScreenShareCard(res.active_app || 'Phone Screen Live', { imageB64: res.image_b64 });
      } else if (!state.displayStream && !state.manualScreenImageB64) {
        state.screenShareOn = false;
        syncLiveButtons();
        showScreenShareCard(
          window.isSecureContext
            ? 'Phone not linked — pick Img 📷 or connect APK/ADB'
            : 'HTTP blocks Browser Share — tap 🔒 HTTPS or 📷 Img',
        );
      }
      const reply = res.suggestion || res.reply || 'Screen checked.';
      addChatMessage('assistant', reply, (res.provider || 'SCREEN').toUpperCase(), res.next_command || '');
      speakText(reply);
    } catch (_) {
      showScreenShareCard('Tap 🔒 HTTPS or 📷 Img to share screen');
      addChatMessage('assistant', 'Screen Share ready once HTTPS link is opened or 📷 Img / Android APK is linked.', 'SCREEN');
    } finally {
      if (state.coreState === 'THINKING') state.coreState = 'IDLE';
    }
  }

  qs('#bubble-btn').addEventListener('click', toggleLiveExperience);
  qs('#live-dock-btn').addEventListener('click', toggleLiveExperience);
  qs('#cc-bubble-btn').addEventListener('click', toggleLiveExperience);
  qs('#screen-share-btn').addEventListener('click', () => triggerScreenShareAndSuggest());
  qs('#cc-share-btn').addEventListener('click', () => triggerScreenShareAndSuggest());
  qs('#suggest-next-chip').addEventListener('click', () => triggerScreenShareAndSuggest('Analyze my current screen and tell me the best next step!'));

  if (qs('#ss-analyze-btn')) {
    qs('#ss-analyze-btn').addEventListener('click', () => triggerScreenShareAndSuggest('What should I do next on this screen?'));
  }
  if (qs('#ss-stop-btn')) {
    qs('#ss-stop-btn').addEventListener('click', () => stopScreenShare());
  }
  if (qs('#screen-file-input')) {
    qs('#screen-file-input').addEventListener('change', (ev) => {
      const file = ev.target.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        state.manualScreenImageB64 = String(reader.result || '');
        state.screenShareOn = true;
        syncLiveButtons();
        showScreenShareCard(`Image: ${file.name}`, { imageB64: state.manualScreenImageB64 });
        triggerScreenShareAndSuggest('Analyze this screenshot and tell me the best next step!');
      };
      reader.readAsDataURL(file);
    });
  }

  /* ---------------- 5. Direct-Audio Voice, Any-Speech Barge-In & Neural Audio ---------------- */
  let ttsDoneCallback = null;
  let activeAudioEl = null;
  let bargeInRec = null;

  // Live Web Audio + MediaRecorder AEC Engine (no slow browser STT; sends direct audio -> Gemini!)
  const audioEngine = {
    active: false,
    stream: null,
    ctx: null,
    analyser: null,
    timer: null,
    recorder: null,
    chunks: [],
    mimeType: 'audio/webm',
    recording: false,
    speechActive: false,
    voiceTicks: 0,
    bargeTicks: 0,
    silenceSince: 0,
    recordStartAt: 0,
  };

  function canUseDirectAudio() {
    return Boolean(
      !isNativeApk() &&
      !isStandaloneApk() &&
      state.token &&
      window.isSecureContext &&
      navigator.mediaDevices &&
      navigator.mediaDevices.getUserMedia &&
      typeof MediaRecorder !== 'undefined' &&
      (window.AudioContext || window.webkitAudioContext)
    );
  }

  function pickRecorderMime() {
    const cands = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
    for (const m of cands) {
      try {
        if (MediaRecorder.isTypeSupported(m)) return m;
      } catch (_) {}
    }
    return 'audio/webm';
  }

  function stopDirectVoiceEngine() {
    audioEngine.active = false;
    state.recognizing = false;
    state.micLevel = 0;
    qs('#mic-btn').classList.remove('listening');
    if (audioEngine.timer) {
      clearInterval(audioEngine.timer);
      audioEngine.timer = null;
    }
    if (audioEngine.recorder && audioEngine.recording) {
      try { audioEngine.recorder.stop(); } catch (_) {}
    }
    audioEngine.recording = false;
    audioEngine.speechActive = false;
    if (audioEngine.stream) {
      try { audioEngine.stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
      audioEngine.stream = null;
    }
    if (audioEngine.ctx) {
      try { audioEngine.ctx.close(); } catch (_) {}
      audioEngine.ctx = null;
    }
    audioEngine.analyser = null;
  }

  function beginDirectUtterance(forceSpeechStarted = false) {
    if (!audioEngine.stream || audioEngine.recording) return;
    audioEngine.chunks = [];
    audioEngine.mimeType = pickRecorderMime();
    const rec = new MediaRecorder(audioEngine.stream, { mimeType: audioEngine.mimeType });
    audioEngine.recorder = rec;
    audioEngine.recording = true;
    audioEngine.speechActive = forceSpeechStarted;
    audioEngine.silenceSince = 0;
    audioEngine.recordStartAt = performance.now();
    state.recognizing = true;
    state.coreState = 'LISTENING';
    qs('#mic-btn').classList.add('listening');
    qs('#voice-status').textContent = 'Direct Voice Active • Speak anything (interrupt anytime)…';

    rec.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) audioEngine.chunks.push(ev.data);
    };
    rec.onstop = () => {
      const hadSpeech = audioEngine.speechActive;
      const blobChunks = audioEngine.chunks.slice();
      audioEngine.recording = false;
      audioEngine.speechActive = false;
      state.recognizing = false;
      qs('#mic-btn').classList.remove('listening');
      if (!hadSpeech || !blobChunks.length) {
        if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
        return;
      }
      const blob = new Blob(blobChunks, { type: audioEngine.mimeType });
      if (blob.size < 1200) {
        if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
        return;
      }
      sendDirectVoiceBlob(blob, audioEngine.mimeType.split(';')[0]);
    };
    rec.start(120);
  }

  function finishDirectUtterance(cancelIfNoSpeech = false) {
    if (!audioEngine.recorder || !audioEngine.recording) return;
    if (cancelIfNoSpeech) audioEngine.speechActive = false;
    try { audioEngine.recorder.stop(); } catch (_) {}
  }

  async function sendDirectVoiceBlob(blob, mimeType) {
    state.coreState = 'THINKING';
    qs('#voice-status').textContent = 'Sending voice directly to Gemini AI…';
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const rd = new FileReader();
        rd.onload = () => resolve(String(rd.result || ''));
        rd.onerror = reject;
        rd.readAsDataURL(blob);
      });
      const b64 = dataUrl.includes(',') ? dataUrl.split(',')[1] : dataUrl;
      const scrImg = await captureActiveScreenIfAny();
      const res = await api('/api/voice_chat', 'POST', {
        audio_b64: b64,
        mime_type: mimeType || 'audio/webm',
        screen_image_b64: scrImg,
        active_app: scrImg ? 'Screen Share' : '',
      });
      if (res.transcript) addChatMessage('user', res.transcript);
      if (typeof res.combat_core === 'boolean') applyThemeState(res.combat_core);
      if (Array.isArray(res.pending_actions)) {
        state.pendingActions = res.pending_actions;
        renderConfirmTray();
      }
      if (res.reply) {
        const metaTag = res.provider ? `${res.provider.toUpperCase()} DIRECT` : 'JARVIS';
        addChatMessage('assistant', res.reply, metaTag, res.next_command || '');
        speakText(res.reply, () => {
          if (audioEngine.active && !audioEngine.recording && (state.liveSession || state.handsFree)) {
            state.coreState = 'LISTENING';
            qs('#voice-status').textContent = 'Listening • Speak anytime to continue or interrupt';
          }
        });
      }
    } catch (_) {
      addChatMessage('assistant', 'Voice check needed — ensure connection or API key.', 'VOICE');
      if (state.coreState === 'THINKING') state.coreState = 'IDLE';
    }
  }

  async function startDirectVoiceEngine(startRecImmediately = true) {
    if (audioEngine.active) {
      if (startRecImmediately && !audioEngine.recording) beginDirectUtterance(true);
      return true;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      src.connect(analyser);

      audioEngine.stream = stream;
      audioEngine.ctx = ctx;
      audioEngine.analyser = analyser;
      audioEngine.active = true;
      audioEngine.voiceTicks = 0;
      audioEngine.bargeTicks = 0;

      const timeBuf = new Float32Array(analyser.fftSize);
      audioEngine.timer = setInterval(() => {
        if (!audioEngine.active || !audioEngine.analyser) return;
        audioEngine.analyser.getFloatTimeDomainData(timeBuf);
        let sum = 0;
        for (let i = 0; i < timeBuf.length; i++) sum += timeBuf[i] * timeBuf[i];
        const rms = Math.sqrt(sum / timeBuf.length);
        state.micLevel = Math.min(1.0, rms * 5.2);

        const now = performance.now();
        // Barge-In: If JARVIS is speaking or thinking and user speaks ANYTHING -> stop JARVIS & capture their voice!
        if (state.coreState === 'SPEAKING' || state.coreState === 'THINKING') {
          if (rms >= 0.042) {
            audioEngine.bargeTicks += 1;
            if (audioEngine.bargeTicks >= 2) {
              audioEngine.bargeTicks = 0;
              stopSpeaking();
              beginDirectUtterance(true);
            }
          } else {
            audioEngine.bargeTicks = 0;
          }
          return;
        }

        if (!audioEngine.recording && (state.liveSession || state.handsFree)) {
          if (rms >= 0.032) {
            audioEngine.voiceTicks += 1;
            if (audioEngine.voiceTicks >= 2) {
              audioEngine.voiceTicks = 0;
              beginDirectUtterance(true);
            }
          } else {
            audioEngine.voiceTicks = 0;
          }
          return;
        }

        if (audioEngine.recording) {
          if (rms >= 0.024) {
            audioEngine.speechActive = true;
            audioEngine.silenceSince = 0;
          } else if (audioEngine.speechActive) {
            if (!audioEngine.silenceSince) audioEngine.silenceSince = now;
            else if (now - audioEngine.silenceSince >= 680) {
              finishDirectUtterance(false);
            }
          } else if (now - audioEngine.recordStartAt >= 5500) {
            finishDirectUtterance(true);
          }
          if (now - audioEngine.recordStartAt >= 12000) {
            finishDirectUtterance(false);
          }
        }
      }, 48);

      if (startRecImmediately) beginDirectUtterance(false);
      return true;
    } catch (_) {
      return false;
    }
  }

  function stopBargeInMonitor() {
    if (bargeInRec) {
      try {
        bargeInRec.onresult = null;
        bargeInRec.onerror = null;
        bargeInRec.onend = null;
        bargeInRec.abort();
      } catch (_) {}
      bargeInRec = null;
    }
  }

  function stopSpeaking() {
    stopBargeInMonitor();
    if (activeAudioEl) {
      try {
        activeAudioEl.onended = null;
        activeAudioEl.onerror = null;
        activeAudioEl.pause();
        activeAudioEl.src = '';
      } catch (_) {}
      activeAudioEl = null;
    }
    try { window.speechSynthesis.cancel(); } catch (_) {}
    if (isNativeApk() && typeof window.JarvisAndroid.stopSpeaking === 'function') {
      try { window.JarvisAndroid.stopSpeaking(); } catch (_) {}
    }
    ttsDoneCallback = null;
    if (state.coreState === 'SPEAKING') state.coreState = 'IDLE';
  }

  function handleBargeInInterrupt(trailingCmd = '') {
    stopSpeaking();
    const tail = (trailingCmd || '').replace(/^[\s,.:;-]+/, '').trim();
    const pureStop = /^(?:ruko|ruk|stop|chup|band\s*karo|bas\s*karo)$/i.test(tail);
    qs('#voice-status').textContent = 'Interrupted — Listening…';
    if (tail && !pureStop) {
      sendCommand(tail, true);
    } else {
      startListening({ autoFollowUp: true });
    }
  }

  window.__jarvisBargeIn = (trailingCmd) => {
    handleBargeInInterrupt(trailingCmd || '');
  };

  window.__jarvisScreenProjectionReady = (ok) => {
    if (ok) {
      state.screenShareOn = true;
      syncLiveButtons();
      showScreenShareCard('Android Live Screen Share ON');
    }
  };

  window.__jarvisDirectVoiceTurn = (transcript, reply, provider, nextCmd, pendingJson, combatCore) => {
    state.recognizing = false;
    qs('#mic-btn').classList.remove('listening');
    if (transcript) addChatMessage('user', transcript);
    if (typeof combatCore === 'boolean') applyThemeState(combatCore);
    try {
      const parsedPending = pendingJson ? JSON.parse(pendingJson) : [];
      if (Array.isArray(parsedPending)) {
        state.pendingActions = parsedPending;
        renderConfirmTray();
      }
    } catch (_) {}
    if (reply) {
      addChatMessage('assistant', reply, provider ? `${provider.toUpperCase()} DIRECT` : 'JARVIS', nextCmd || '');
      speakText(reply);
    } else if (state.coreState === 'THINKING') {
      state.coreState = 'IDLE';
    }
  };

  function startBargeInMonitor() {
    stopBargeInMonitor();
    // If Web Audio AEC direct mic engine is active, it handles instant RMS barge-in automatically
    if (audioEngine.active || isNativeApk()) return;
    if (!(state.liveSession || state.handsFree)) return;
    const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Rec) return;
    try {
      const rec = new Rec();
      rec.lang = state.voiceLang;
      rec.continuous = true;
      rec.interimResults = true;
      rec.maxAlternatives = 1;
      bargeInRec = rec;
      let interruptedOnce = false;
      rec.onresult = (ev) => {
        if (state.coreState !== 'SPEAKING' && !interruptedOnce) return;
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const phrase = (ev.results[i][0]?.transcript || '').trim();
          if (phrase.length < 2) continue;
          if (!interruptedOnce) {
            interruptedOnce = true;
            stopSpeaking();
            qs('#voice-status').textContent = `Hearing: ${phrase}`;
          }
          if (ev.results[i].isFinal) {
            stopBargeInMonitor();
            handleBargeInInterrupt(phrase);
            return;
          }
        }
      };
      rec.onerror = () => {};
      rec.onend = () => {
        if (bargeInRec === rec && state.coreState === 'SPEAKING' && (state.liveSession || state.handsFree)) {
          setTimeout(() => {
            if (state.coreState === 'SPEAKING' && bargeInRec === rec) {
              try { rec.start(); } catch (_) {}
            }
          }, 180);
        }
      };
      rec.start();
    } catch (_) {}
  }

  function speakText(text, onDone = null) {
    const clean = (text || '').replace(/\([^)]*\)/g, '').trim();
    if (!state.voiceEnabled || !clean) {
      if (typeof onDone === 'function') onDone();
      return;
    }

    stopSpeaking();

    state.coreState = 'SPEAKING';
    const done = () => {
      stopBargeInMonitor();
      if (state.coreState === 'SPEAKING') state.coreState = 'IDLE';
      ttsDoneCallback = null;
      if (typeof onDone === 'function') onDone();
    };
    ttsDoneCallback = done;
    startBargeInMonitor();

    if (!isStandaloneApk() && state.token) {
      try {
        const ttsUrl = `/api/tts?text=${encodeURIComponent(clean.slice(0, 420))}&token=${encodeURIComponent(state.token)}&_ts=${Date.now()}`;
        const audio = new Audio(ttsUrl);
        activeAudioEl = audio;
        let finished = false;
        const finishOnce = () => {
          if (finished) return;
          finished = true;
          if (activeAudioEl === audio) activeAudioEl = null;
          done();
        };
        audio.onended = finishOnce;
        audio.onerror = () => {
          if (finished) return;
          finished = true;
          if (activeAudioEl === audio) activeAudioEl = null;
          fallbackSystemSpeak(clean, done);
        };
        const playPromise = audio.play();
        if (playPromise && typeof playPromise.catch === 'function') {
          playPromise.catch(() => {
            if (!finished) {
              finished = true;
              fallbackSystemSpeak(clean, done);
            }
          });
        }
        return;
      } catch (_) {}
    }

    fallbackSystemSpeak(clean, done);
  }

  function fallbackSystemSpeak(clean, done) {
    if (isNativeApk()) {
      window.JarvisAndroid.speak(clean.slice(0, 500), state.voiceLang);
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(clean);
      const voices = window.speechSynthesis.getVoices();
      const ukVoice = voices.find((v) => /en[-_]GB/i.test(v.lang) && /male|george|daniel|ryan|google uk english male/i.test(v.name))
        || voices.find((v) => /en[-_]GB/i.test(v.lang));
      if (ukVoice) utt.voice = ukVoice;
      utt.lang = /[\u0900-\u097F]/.test(clean) ? 'hi-IN' : 'en-GB';
      utt.rate = 1.01;
      utt.pitch = 0.96;
      utt.onend = done;
      utt.onerror = done;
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

  window.__jarvisVoicePartial = (partialText) => {
    if (partialText && partialText.trim()) {
      qs('#voice-status').textContent = `Hearing: ${partialText.trim()}`;
    }
  };

  window.__jarvisVoiceResult = (spokenText) => {
    state.recognizing = false;
    state.autoFollowUpArmed = false;
    qs('#mic-btn').classList.remove('listening');
    if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
    updateVoiceHint();
    let clean = (spokenText || '').trim();
    if (!clean) {
      if (state.liveSession || state.handsFree) setTimeout(() => startListening({ autoFollowUp: true }), 280);
      return;
    }
    if (['stop listening', 'band karo', 'bas karo', 'sleep jarvis', 'stop live'].includes(clean.toLowerCase())) {
      state.liveSession = false;
      syncLiveButtons();
      stopSpeaking();
      qs('#voice-status').textContent = 'Voice paused — tap Mic or LIVE anytime';
      return;
    }
    const wakeOnlyMatch = clean.match(/^(?:hey|suno|ok|okay|hi)\s+jarvis\b[,\s.:;-]*(.*)$/i)
      || clean.match(/^jarvis\s+suno\b[,\s.:;-]*(.*)$/i);
    if (wakeOnlyMatch) {
      const rest = (wakeOnlyMatch[1] || '').trim();
      if (!rest) {
        speakText('Haan bhai, bolo?', () => startListening({ autoFollowUp: true }));
        return;
      }
      clean = rest;
    }
    sendCommand(clean, true);
  };

  window.__jarvisVoiceError = (code) => {
    state.recognizing = false;
    qs('#mic-btn').classList.remove('listening');
    if (state.coreState === 'LISTENING') state.coreState = 'IDLE';
    const wasFollowUp = state.autoFollowUpArmed;
    state.autoFollowUpArmed = false;
    if (code !== 9 && (state.liveSession || (wasFollowUp && (code === 6 || code === 7 || code === 8)))) {
      const waitMs = code === 8 ? 850 : 350;
      setTimeout(() => startListening({ autoFollowUp: true }), waitMs);
      return;
    }
    qs('#voice-status').textContent = code === 9
      ? 'Allow Microphone permission for JARVIS'
      : 'No speech caught — tap Mic or LIVE to speak';
  };

  async function startListening(opts = {}) {
    if (state.recognizing) return;
    if (isNativeApk()) {
      if (state.nativeStatus.bubble_running) {
        // Floating Live Orb owns the Android SpeechRecognizer cleanly so double mics don't collide!
        qs('#voice-status').textContent = 'LIVE Orb active over screen — speak anytime';
        return;
      }
      state.recognizing = true;
      state.autoFollowUpArmed = Boolean(opts.autoFollowUp || state.liveSession);
      state.coreState = 'LISTENING';
      qs('#mic-btn').classList.add('listening');
      qs('#voice-status').textContent = opts.autoFollowUp
        ? 'Listening • Speak next command (or Yes/No)…'
        : 'Listening… Speak English, Hinglish or Hindi';
      window.JarvisAndroid.startVoiceInput(state.voiceLang);
      return;
    }

    if (canUseDirectAudio()) {
      const started = await startDirectVoiceEngine(!opts.passiveOnly);
      if (started) return;
    }

    const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Rec) {
      addChatMessage(
        'assistant',
        !window.isSecureContext && state.httpsUrl
          ? `Direct Voice mic needs HTTPS — open ${state.httpsUrl} or tap 🎙 in Chrome.`
          : 'Speech recognition works inside Chrome / Android Companion APK.',
        'VOICE'
      );
      return;
    }
    const rec = new Rec();
    rec.lang = state.voiceLang;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    state.recognizing = true;
    state.autoFollowUpArmed = Boolean(opts.autoFollowUp || state.liveSession);
    state.coreState = 'LISTENING';
    qs('#mic-btn').classList.add('listening');
    qs('#voice-status').textContent = 'Listening… Speak clearly';

    let finalStr = '';
    rec.onresult = (ev) => {
      let interim = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        if (ev.results[i].isFinal) finalStr += ev.results[i][0].transcript;
        else interim += ev.results[i][0].transcript;
      }
      if (interim) window.__jarvisVoicePartial(interim);
      if (finalStr) window.__jarvisVoiceResult(finalStr);
    };
    rec.onerror = (ev) => window.__jarvisVoiceError(ev?.error === 'no-speech' ? 6 : 7);
    rec.onend = () => {
      if (state.recognizing && !finalStr) window.__jarvisVoiceError(7);
    };
    rec.start();
  }

  function updateVoiceHint() {
    qs('#voice-status').textContent = state.screenShareOn
      ? 'SCREEN SHARE LIVE • Ask "Aage kya karu?" for visual next steps'
      : (state.liveSession
        ? 'LIVE ON • Continuously listening across WhatsApp, CapCut & all apps'
        : 'Tap LIVE to talk & control any app • Tap 🖥 for Screen Share suggestions');
  }

  /* ---------------- 6. Theme & Confirm Actions ---------------- */
  function applyThemeState(combatCore) {
    state.combatCore = Boolean(combatCore);
    document.body.classList.toggle('combat-core', state.combatCore);
    qs('#combat-btn').classList.toggle('active', state.combatCore);
    const sBtn = qs('#set-combat-btn');
    if (sBtn) {
      sBtn.textContent = state.combatCore ? 'ON' : 'OFF';
      sBtn.classList.toggle('on', state.combatCore);
    }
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
          <button class="btn-confirm" type="button">✓ CONFIRM</button>
          <button class="btn-cancel" type="button">✕ CANCEL</button>
        </div>
      `;
      const editBox = card.querySelector('.confirm-edit');
      editBox.value = act.payload_text || act.summary || '';
      card.querySelector('.btn-confirm').addEventListener('click', async () => {
        if ((state.liveSession || state.handsFree) && isNativeApk() && typeof window.JarvisAndroid.ensureLiveOverlayHandoff === 'function') {
          window.JarvisAndroid.ensureLiveOverlayHandoff();
        }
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
    const dot = qs('#hdr-dot');
    const sub = qs('#bridge-sub');
    const online = bridge.android_connected || bridge.adb_connected || isNativeApk();
    dot.classList.toggle('online', Boolean(online));

    if (bridge.standalone_mode || bridge.standalone) {
      sub.textContent = bridge.accessibility_enabled ? 'STANDALONE • ACC ON' : 'STANDALONE PHONE';
    } else if (bridge.android_connected) {
      sub.textContent = `${bridge.android_device || 'PHONE'} • ${bridge.accessibility_enabled ? 'ACC ON' : 'ACC OFF'}`;
    } else if (bridge.adb_connected) {
      sub.textContent = `ADB LINKED`;
    } else {
      sub.textContent = 'PC LINK STANDBY';
    }

    const kv = qs('#bridge-details');
    if (kv) {
      if (bridge.standalone_mode || bridge.standalone) {
        kv.innerHTML = [
          `Mode: <b>Standalone Phone APK</b>`,
          `Accessibility Agent: <b>${bridge.accessibility_enabled ? 'ENABLED' : 'OFF (Open Settings above)'}</b>`,
          `Device Gemini AI: <b>${bridge.has_device_gemini_key || bridge.device_gemini_configured ? 'CONFIGURED' : 'LOCAL ACTIONS ONLY'}</b>`,
        ].join('<br>');
      } else {
        kv.innerHTML = [
          `APK WebSocket: <b>${bridge.android_connected ? bridge.android_device : 'Not Connected'}</b>`,
          `Accessibility Control: <b>${bridge.accessibility_enabled ? 'ENABLED' : 'OFF'}</b>`,
          `Wireless ADB: <b>${bridge.adb_connected ? bridge.adb_target : 'Not Connected'}</b>`,
        ].join('<br>');
      }
    }
    if (Array.isArray(bridge.latest_screen_nodes)) renderScreenNodes(bridge.latest_screen_nodes);
  }

  function renderScreenNodes(nodes) {
    const box = qs('#screen-nodes');
    box.innerHTML = '';
    const valid = (nodes || []).filter((n) => (n.label || '').trim());
    box.classList.toggle('hidden', valid.length === 0);
    for (const n of valid.slice(0, 14)) {
      const label = (n.label || '').trim();
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'node-chip';
      chip.textContent = label.slice(0, 22);
      chip.addEventListener('click', () => sendCommand(`tap ${label}`));
      box.appendChild(chip);
    }
  }

  async function sendCommand(rawText, fromVoice = false) {
    const text = rawText.trim();
    if (!text) return;
    addChatMessage('user', text);
    state.coreState = 'THINKING';

    const isLiveEditGoal = (/\bcapcut\b/i.test(text) && /\b(?:edit|samne|video|banao)\b/i.test(text))
      || (/\bsamne\b/i.test(text) && /\bedit\b/i.test(text));
    if (isLiveEditGoal && isNativeApk() && typeof window.JarvisAndroid.startLiveGoal === 'function') {
      const okGoal = window.JarvisAndroid.startLiveGoal(text);
      if (okGoal) {
        state.liveSession = true;
        applyNativeStatus({ bubble_running: true, screen_share: true });
        addChatMessage('assistant', 'Opening CapCut in front of you & executing edit steps live with Floating Orb!', 'LIVE AGENT');
        return;
      }
    }

    const mightSwitchApp = /\b(?:open|launch|start|kholo|khol|chalao|chalu|whatsapp|instagram|insta|capcut|youtube|linkedin|chrome|spotify|gmail|snapchat|telegram|gallery|photos|camera|pic|photo|selfie|chat)\b/i.test(text);
    if ((fromVoice || state.liveSession || state.handsFree) && mightSwitchApp && isNativeApk() && typeof window.JarvisAndroid.ensureLiveOverlayHandoff === 'function') {
      const handedOff = window.JarvisAndroid.ensureLiveOverlayHandoff();
      if (handedOff) applyNativeStatus({ bubble_running: true });
    }

    try {
      const screenImg = await captureActiveScreenIfAny();
      const res = await api('/api/chat', 'POST', {
        text,
        screen_image_b64: screenImg,
        active_app: screenImg ? 'Screen Share' : '',
      });
      if (typeof res.combat_core === 'boolean') applyThemeState(res.combat_core);
      if (Array.isArray(res.pending_actions)) {
        state.pendingActions = res.pending_actions;
        renderConfirmTray();
      }
      const needsConfirmFollowUp = Boolean(
        res.await_voice_confirm || (res.pending_actions && res.pending_actions.length)
      );
      const keepContinuous = state.liveSession || state.handsFree || needsConfirmFollowUp;
      if (res.reply) {
        addChatMessage('assistant', res.reply, res.provider ? `${res.provider.toUpperCase()}` : 'JARVIS', res.next_command || '');
        speakText(res.reply, () => {
          if (keepContinuous && (fromVoice || state.handsFree || state.liveSession)) {
            startListening({ autoFollowUp: true });
          }
        });
      } else if (keepContinuous && (fromVoice || state.handsFree || state.liveSession)) {
        startListening({ autoFollowUp: true });
      }
    } catch (_) {
      addChatMessage('assistant', 'Connection check needed — verify server or pairing token in SETTINGS.', 'ERROR');
    } finally {
      if (!state.recognizing && state.coreState === 'THINKING') state.coreState = 'IDLE';
    }
  }

  /* ---------------- 7. Multi-Clip Video Studio (4-5+ Raw Videos, Auto-Crop & Scorecard) ---------------- */
  function renderBlueprint(bp) {
    if (!bp) return;
    state.studio.blueprint = bp;
    const box = qs('#blueprint-box');
    const badges = qs('#bp-badges');
    const list = qs('#bp-recipe');
    box.classList.remove('hidden');

    badges.innerHTML = '';
    for (const label of [
      bp.aspect_label || `${bp.width}x${bp.height}`,
      `Avg Cut ${bp.avg_cut_duration_s}s`,
      bp.color_mood || 'Balanced',
      `${(bp.cut_timestamps_s || []).length} Cuts`,
    ]) {
      const sp = document.createElement('span');
      sp.className = 'pill';
      sp.textContent = label;
      badges.appendChild(sp);
    }

    list.innerHTML = '';
    for (const line of bp.capcut_recipe || []) {
      const li = document.createElement('li');
      li.textContent = line;
      list.appendChild(li);
    }
  }

  function renderClipRankings(rankings) {
    const box = qs('#clip-rankings-box');
    const list = qs('#clip-rankings-list');
    list.innerHTML = '';
    if (!rankings || !rankings.length) {
      box.classList.add('hidden');
      return;
    }
    box.classList.remove('hidden');
    for (const item of rankings) {
      const row = document.createElement('div');
      row.className = `rank-item ${item.rank === 1 ? 'top' : ''}`;
      const info = document.createElement('div');
      info.className = 'rank-info';
      const title = document.createElement('div');
      title.className = 'rank-title';
      title.textContent = `#${item.rank} ${item.file} — ${item.score}/100`;
      const sub = document.createElement('div');
      sub.className = 'rank-sub';
      const winStr = Array.isArray(item.best_window_s) ? `${item.best_window_s[0]}s–${item.best_window_s[1]}s` : '';
      sub.textContent = `${item.verdict} • Best ${winStr}`;
      info.appendChild(title);
      info.appendChild(sub);
      row.appendChild(info);

      if (item.download_url) {
        const dl = document.createElement('a');
        dl.className = 'rank-dl';
        dl.href = `${item.download_url}&token=${encodeURIComponent(state.token)}`;
        dl.download = item.cropped_file || `cropped_clip_${item.rank}.mp4`;
        dl.textContent = '⬇ Crop';
        row.appendChild(dl);
      }
      list.appendChild(row);
    }
  }

  function uploadSingleVideo(role, file, resetTargets = false, onProgress = null) {
    return new Promise((resolve, reject) => {
      if (!file || file.size <= 0) {
        reject(new Error('Selected video file is empty.'));
        return;
      }
      if (file.size > 200 * 1024 * 1024) {
        reject(new Error('Video exceeds 200 MB limit. Trim it under 200 MB or use CapCut live editing.'));
        return;
      }
      const url = `/api/video/upload?role=${encodeURIComponent(role)}&reset=${resetTargets ? '1' : '0'}&filename=${encodeURIComponent(file.name)}`;
      const xhr = new XMLHttpRequest();
      xhr.open('POST', url, true);
      xhr.timeout = 180000;
      xhr.setRequestHeader('Authorization', `Bearer ${state.token}`);
      xhr.setRequestHeader('Content-Type', file.type || 'video/mp4');
      xhr.upload.onprogress = (evt) => {
        if (evt.lengthComputable && typeof onProgress === 'function') {
          onProgress(Math.min(99, Math.round((evt.loaded / evt.total) * 100)));
        }
      };
      xhr.onload = () => {
        let data = null;
        try {
          data = JSON.parse(xhr.responseText || '{}');
        } catch (_) {
          data = null;
        }
        if (xhr.status >= 200 && xhr.status < 300 && data && data.ok) {
          resolve(data);
        } else {
          reject(new Error((data && data.error) || `Upload failed (HTTP ${xhr.status || 0})`));
        }
      };
      xhr.onerror = () => reject(new Error('Network error while uploading video. Check PC server connection.'));
      xhr.ontimeout = () => reject(new Error('Video upload timed out — try a shorter clip or check Wi-Fi.'));
      xhr.send(file);
    });
  }

  function renderQueuedClips() {
    const wrap = qs('#queued-clips-list');
    const files = state.studio.targetFileObjs || [];
    const uploaded = state.studio.targetUploadedNames || [];
    const count = Math.max(files.length, uploaded.length);
    const clearBtn = qs('#clear-batch-btn');
    const labelEl = qs('#target-file-label');

    if (count === 0) {
      wrap.classList.add('hidden');
      wrap.innerHTML = '';
      clearBtn.classList.add('hidden');
      labelEl.textContent = 'Pick 1 Video…';
      labelEl.closest('.drop-tile').classList.remove('ready');
      qs('#target-batch-count').textContent = '0 clips uploaded';
      return;
    }

    clearBtn.classList.remove('hidden');
    labelEl.closest('.drop-tile').classList.add('ready');
    labelEl.textContent = count === 1
      ? (files[0]?.name || uploaded[0] || '1 video ready')
      : `${count} videos ready (+ to add more)`;
    qs('#target-batch-count').textContent = isStandaloneApk()
      ? `${count} clip${count > 1 ? 's' : ''} queued (link PC Server to upload & render)`
      : `${uploaded.length || count} clip${count > 1 ? 's' : ''} uploaded & ready`;

    wrap.classList.remove('hidden');
    wrap.innerHTML = '';
    const displayCount = Math.max(files.length, uploaded.length);
    for (let i = 0; i < displayCount; i++) {
      const f = files[i];
      const name = f ? f.name : (uploaded[i] || `clip_${i + 1}.mp4`);
      const mb = f ? ` (${(f.size / (1024 * 1024)).toFixed(1)} MB)` : '';
      const chip = document.createElement('div');
      chip.className = 'queued-chip';
      const lbl = document.createElement('span');
      lbl.textContent = `#${i + 1} ${name}${mb}`;
      chip.appendChild(lbl);
      wrap.appendChild(chip);
    }
  }

  async function handleRawVideoPick(fileList, appendMode) {
    const picked = Array.from(fileList || []);
    if (!picked.length) return;

    if (!appendMode) {
      state.studio.targetFileObjs = [picked[0]];
      state.studio.targetUploadedNames = [];
    } else {
      state.studio.targetFileObjs = [...(state.studio.targetFileObjs || []), ...picked];
    }
    renderQueuedClips();

    if (isStandaloneApk()) {
      qs('#studio-status').textContent = 'Clip added! Link PC Server in SETTINGS to auto-crop & score, or use + Add Video / CapCut live editing.';
      return;
    }

    qs('#studio-engine-pill').textContent = 'UPLOADING…';
    try {
      const filesToSend = appendMode ? picked : [picked[0]];
      for (let i = 0; i < filesToSend.length; i++) {
        const shouldReset = !appendMode && i === 0;
        const f = filesToSend[i];
        qs('#studio-status').textContent = `Uploading ${f.name} (0%)…`;
        const data = await uploadSingleVideo('target', f, shouldReset, (pct) => {
          qs('#studio-status').textContent = `Uploading ${f.name} (${pct}%)…`;
        });
        state.studio.targetUploadedNames = data.target_files || [...state.studio.targetUploadedNames, data.file];
      }
      renderQueuedClips();
      const total = state.studio.targetUploadedNames.length;
      qs('#studio-engine-pill').textContent = 'READY';
      qs('#studio-status').textContent = total === 1
        ? 'Video uploaded! Tap "+ Add Video" to add more clips, or tap Auto-Crop & Match Style!'
        : `${total} clips uploaded & ready! Add more with + or tap Auto-Crop & Match Style.`;
    } catch (err) {
      qs('#studio-engine-pill').textContent = 'ERROR';
      qs('#studio-status').textContent = err.message || 'Video upload failed';
    }
  }

  qs('#ref-video-input').addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    state.studio.refFileObj = file || null;
    if (!file) return;
    const labelEl = qs('#ref-file-label');
    labelEl.textContent = `${file.name} (${(file.size / (1024 * 1024)).toFixed(1)} MB)`;
    labelEl.closest('.drop-tile').classList.add('ready');

    if (isStandaloneApk()) {
      qs('#studio-status').textContent = 'Standalone mode: link PC Server in SETTINGS to auto-render & score clips, or use Live Orb + Screen Share below!';
      return;
    }

    qs('#studio-engine-pill').textContent = 'ANALYZING…';
    qs('#studio-status').textContent = `Uploading reference ${file.name} (0%)…`;
    try {
      const data = await uploadSingleVideo('ref', file, false, (pct) => {
        qs('#studio-status').textContent = `Uploading reference ${file.name} (${pct}%)…`;
      });
      state.studio.refUploadedName = data.file;
      if (data.blueprint) renderBlueprint(data.blueprint);
      qs('#studio-engine-pill').textContent = 'READY';
      qs('#studio-status').textContent = `Reference analyzed (${data.blueprint?.pacing_style || 'Ready'}). Now upload your first video!`;
    } catch (err) {
      qs('#studio-engine-pill').textContent = 'ERROR';
      qs('#studio-status').textContent = err.message || 'Reference upload failed';
    } finally {
      e.target.value = '';
    }
  });

  qs('#target-video-input').addEventListener('change', async (e) => {
    await handleRawVideoPick(e.target.files, false);
    e.target.value = '';
  });

  qs('#target-add-input').addEventListener('change', async (e) => {
    await handleRawVideoPick(e.target.files, true);
    e.target.value = '';
  });

  qs('#clear-batch-btn').addEventListener('click', async () => {
    state.studio.targetFileObjs = [];
    state.studio.targetUploadedNames = [];
    renderQueuedClips();
    qs('#clip-rankings-box').classList.add('hidden');
    if (!isStandaloneApk()) {
      try { await api('/api/video/clear', 'POST', {}); } catch (_) {}
    }
  });

  qs('#render-match-btn').addEventListener('click', async () => {
    if (isStandaloneApk()) {
      qs('#studio-status').textContent = 'Link PC Server in SETTINGS for server-side auto-crop & scoring, or use Live Orb + Screen Share below!';
      return;
    }
    const statusEl = qs('#studio-status');
    const pill = qs('#studio-engine-pill');
    const useRefAudio = Boolean(qs('#use-ref-audio-chk').checked);
    pill.textContent = 'SCORING…';
    statusEl.textContent = 'Evaluating sharpness, motion & lighting across clips, cropping best parts & matching style…';
    try {
      const res = await api('/api/video/match_edit', 'POST', {
        ref_file: state.studio.refUploadedName,
        target_files: state.studio.targetUploadedNames,
        use_reference_audio: useRefAudio,
      });
      if (!res.ok) throw new Error(res.error || 'Render failed');
      if (res.blueprint) renderBlueprint(res.blueprint);
      renderClipRankings(res.rankings || res.render?.rankings || []);
      const r = res.render;
      pill.textContent = 'DONE';
      statusEl.textContent = `Evaluated ${r.clips_evaluated || 1} clip(s), picked top moments into ${r.duration_s}s edit (${r.width}x${r.height}). Download final edit or any individual cropped clip below!`;

      const fullUrl = `${res.download_url}&token=${encodeURIComponent(state.token)}`;
      const previewBox = qs('#render-preview-box');
      const videoEl = qs('#rendered-video-player');
      const dlEl = qs('#download-render-btn');
      videoEl.src = fullUrl;
      dlEl.href = fullUrl;
      dlEl.download = r.output_file;
      previewBox.classList.remove('hidden');
      const topPick = (res.rankings || [])[0];
      speakText(topPick
        ? `Scored ${r.clips_evaluated} clips, Sir. ${topPick.file} ranked best at ${Math.round(topPick.score)} percent. Final edit and individual cropped clips are ready.`
        : `Your style-matched edit is ready, Sir.`);
    } catch (err) {
      pill.textContent = 'READY';
      statusEl.textContent = err.message || 'Upload at least 1 raw video first.';
    }
  });

  qs('#cc-open-btn').addEventListener('click', async () => {
    if (isNativeApk() && typeof window.JarvisAndroid.ensureLiveOverlayHandoff === 'function') {
      window.JarvisAndroid.ensureLiveOverlayHandoff();
    }
    const res = await api('/api/app/launch', 'POST', { app: 'CapCut' });
    addChatMessage('assistant', res.message || 'Opening CapCut', 'CAPCUT');
  });

  const ccLiveEditBtn = qs('#cc-live-edit-btn');
  if (ccLiveEditBtn) {
    ccLiveEditBtn.addEventListener('click', () => {
      if (isNativeApk() && typeof window.JarvisAndroid.startLiveGoal === 'function') {
        const started = window.JarvisAndroid.startLiveGoal('Mere samne CapCut khol ke video edit karo');
        if (started) {
          applyNativeStatus({ bubble_running: true, screen_share: true });
        }
      } else {
        addChatMessage(
          'assistant',
          'Install the Android APK (SETTINGS -> Install APK) so JARVIS can open CapCut directly on your phone and tap New Project / select clip / apply edits live in front of you!',
          'APK FEATURE'
        );
      }
    });
  }

  /* ---------------- 8. WebSocket & Bootstrap ---------------- */
  function connectWebSocket() {
    const useTls = location.protocol === 'https:';
    const targetPort = useTls ? (state.wssPort || state.wsPort) : state.wsPort;
    if (!targetPort || !state.token) return;
    const proto = useTls ? 'wss' : 'ws';
    const ws = new WebSocket(`${proto}://${location.hostname}:${targetPort}/ws/client?token=${encodeURIComponent(state.token)}`);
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
        } else if (msg.type === 'screen_nodes') {
          renderScreenNodes(msg.nodes || []);
        } else if (msg.type === 'screen_frame' && msg.image_b64) {
          state.screenShareOn = true;
          syncLiveButtons();
          showScreenShareCard(msg.active_app || 'Live Phone Screen', { imageB64: msg.image_b64 });
        }
      } catch (_) {}
    };
  }

  async function bootstrap() {
    refreshNativeStatus();
    const standalone = isStandaloneApk();
    if (!standalone && !state.token) {
      qs('#pair-overlay').classList.remove('hidden');
      return;
    }
    try {
      const data = await api('/api/bootstrap');
      qs('#pair-overlay').classList.add('hidden');
      state.wsPort = data.ws_port;
      state.wssPort = data.wss_port || 0;
      state.httpsUrl = data.https_url || '';

      const keyBox = qs('#device-key-box');
      if (keyBox) keyBox.classList.toggle('hidden', !standalone);

      const adbWrap = qs('#adb-wrap');
      if (adbWrap) adbWrap.classList.toggle('hidden', standalone);

      const pwaBtn = qs('#pwa-install-btn');
      if (pwaBtn) pwaBtn.classList.toggle('hidden', standalone);

      const dlBtn = qs('#apk-download-btn');
      if (dlBtn) {
        if (standalone || data.apk_ready !== true) {
          dlBtn.classList.add('hidden');
        } else {
          dlBtn.classList.remove('hidden');
          dlBtn.textContent = '⬇ ANDROID ACCESSIBILITY APK';
        }
      }

      const unpairBtn = qs('#unpair-btn');
      if (unpairBtn) unpairBtn.classList.toggle('hidden', standalone);

      renderBridge(data.bridge);
      if ((data.messages || []).length === 0) {
        addChatMessage(
          'assistant',
          standalone
            ? 'JARVIS Phone Agent ready. Tap LIVE to stay active over WhatsApp, CapCut & any app, or 🖥 for Screen Share suggestions!'
            : 'JARVIS Mobile Agent online, Sir. Use LIVE + Screen Share for live app control, or drop 4–5+ raw clips in STUDIO.',
          'READY'
        );
      } else {
        for (const m of data.messages) addChatMessage(m.role, m.text, m.meta);
      }
      if (!standalone) connectWebSocket();
    } catch (_) {}
  }

  /* ---------------- 9. Bindings (Core, Quick Chips, Settings) ---------------- */
  qs('#cmd-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const inp = qs('#cmd-input');
    const txt = inp.value;
    inp.value = '';
    sendCommand(txt);
  });

  qs('#mic-btn').addEventListener('click', () => {
    if (audioEngine.recording) {
      finishDirectUtterance(false);
      return;
    }
    if (state.coreState === 'SPEAKING' || state.coreState === 'THINKING') {
      stopSpeaking();
      startListening({ autoFollowUp: state.handsFree || state.liveSession });
      return;
    }
    startListening({ autoFollowUp: state.handsFree || state.liveSession });
  });

  qsa('.q-chip[data-cmd], [data-cmd]').forEach((btn) => {
    btn.addEventListener('click', () => sendCommand(btn.dataset.cmd || btn.textContent, true));
  });

  async function toggleCombat() {
    const next = !state.combatCore;
    applyThemeState(next);
    try { await api('/api/theme', 'POST', { combat_core: next }); } catch (_) {}
  }
  qs('#combat-btn').addEventListener('click', toggleCombat);
  qs('#set-combat-btn').addEventListener('click', toggleCombat);

  function syncSettingsToggles() {
    const vBtn = qs('#set-voice-btn');
    vBtn.textContent = state.voiceEnabled ? 'ON' : 'OFF';
    vBtn.classList.toggle('on', state.voiceEnabled);

    const hBtn = qs('#set-hf-btn');
    hBtn.textContent = state.handsFree ? 'AUTO' : 'TAP';
    hBtn.classList.toggle('on', state.handsFree);

    qs('#lang-select').value = state.voiceLang;
    updateVoiceHint();
  }
  syncSettingsToggles();

  qs('#set-voice-btn').addEventListener('click', () => {
    state.voiceEnabled = !state.voiceEnabled;
    localStorage.setItem('jarvis_voice_on', state.voiceEnabled ? '1' : '0');
    syncSettingsToggles();
  });

  qs('#set-hf-btn').addEventListener('click', () => {
    state.handsFree = !state.handsFree;
    localStorage.setItem('jarvis_hands_free', state.handsFree ? '1' : '0');
    syncSettingsToggles();
  });

  qs('#lang-select').addEventListener('change', (e) => {
    state.voiceLang = e.target.value;
    localStorage.setItem('jarvis_voice_lang', state.voiceLang);
  });

  qs('#set-bubble-btn').addEventListener('click', toggleLiveExperience);
  qs('#set-wake-btn').addEventListener('click', () => {
    if (!isNativeApk() || typeof window.JarvisAndroid.setWakeEnabled !== 'function') return;
    const next = !state.nativeStatus.wake_enabled;
    window.JarvisAndroid.setWakeEnabled(next);
    applyNativeStatus({ wake_enabled: next });
  });
  qs('#set-acc-btn').addEventListener('click', () => {
    if (isNativeApk()) window.JarvisAndroid.openAccessibilitySettings();
  });
  qs('#set-ovl-btn').addEventListener('click', () => {
    if (isNativeApk()) window.JarvisAndroid.openOverlaySettings();
  });

  qs('#save-srv-btn').addEventListener('click', () => {
    if (!isNativeApk() || typeof window.JarvisAndroid.saveServerConfig !== 'function') return;
    const h = qs('#srv-host-input').value.trim();
    const p = parseInt(qs('#srv-port-input').value.trim() || '8765', 10) || 8765;
    const t = qs('#srv-token-input').value.trim();
    window.JarvisAndroid.saveServerConfig(h, p, t);
  });
  qs('#standalone-srv-btn').addEventListener('click', () => {
    if (!isNativeApk() || typeof window.JarvisAndroid.saveServerConfig !== 'function') return;
    window.JarvisAndroid.saveServerConfig('', 8765, '');
  });

  qs('#save-device-key-btn').addEventListener('click', async () => {
    const k = qs('#device-gemini-key').value.trim();
    const res = await api('/api/device_gemini_key', 'POST', { api_key: k });
    qs('#device-key-msg').textContent = res.has_key
      ? 'Gemini key saved privately on this device.'
      : 'Device Gemini key cleared.';
    if (res.bridge) renderBridge(res.bridge);
  });

  qs('#adb-btn').addEventListener('click', async () => {
    const ep = qs('#adb-input').value.trim();
    qs('#adb-msg').textContent = 'Connecting ADB…';
    const res = await api('/api/adb/connect', 'POST', { endpoint: ep });
    qs('#adb-msg').textContent = res.message || 'Done.';
    if (res.bridge) renderBridge(res.bridge);
  });

  let deferredInstallPrompt = null;
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
  });

  const pwaInstallBtn = qs('#pwa-install-btn');
  if (pwaInstallBtn) {
    pwaInstallBtn.addEventListener('click', async () => {
      const msgEl = qs('#apk-dl-msg');
      if (deferredInstallPrompt) {
        deferredInstallPrompt.prompt();
        const choice = await deferredInstallPrompt.userChoice;
        deferredInstallPrompt = null;
        if (msgEl) msgEl.textContent = choice.outcome === 'accepted' ? 'JARVIS added to your Home Screen!' : '';
        return;
      }
      if (msgEl) {
        msgEl.textContent = 'Open Chrome menu (⋮) -> Tap "Add to Home screen" / "Install app" to run JARVIS as a standalone Mobile App (no APK needed).';
      }
    });
  }

  const apkDlBtn = qs('#apk-download-btn');
  if (apkDlBtn) {
    apkDlBtn.addEventListener('click', async () => {
      const msgEl = qs('#apk-dl-msg');
      if (!state.token) return;
      if (msgEl) msgEl.textContent = 'Checking APK package…';
      try {
        const dlUrl = `/download/jarvis-phone-agent.apk?token=${encodeURIComponent(state.token)}`;
        const resp = await fetch(dlUrl);
        const ctype = (resp.headers.get('content-type') || '').toLowerCase();
        if (!resp.ok || !ctype.includes('android.package-archive')) {
          if (msgEl) {
            msgEl.textContent = 'Restart PC JARVIS server (`python main.py`) before downloading APK, or tap INSTALL AS MOBILE APP above.';
          }
          return;
        }
        const blob = await resp.blob();
        const blobUrl = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = blobUrl;
        a.download = 'JarvisPhoneAgent.apk';
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(blobUrl), 2500);
        if (msgEl) msgEl.textContent = 'Downloading JarvisPhoneAgent.apk…';
      } catch (_) {
        if (msgEl) msgEl.textContent = 'Could not fetch APK from server.';
      }
    });
  }

  qs('#unpair-btn').addEventListener('click', () => {
    localStorage.removeItem('jarvis_mobile_token');
    state.token = '';
    location.href = '/';
  });

  qs('#pair-btn').addEventListener('click', async () => {
    const val = qs('#pin-input').value.trim();
    qs('#pair-err').textContent = '';
    try {
      const res = await fetch('/api/pair', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(val.length <= 8 ? { pin: val } : { token: val }),
      });
      const data = await res.json();
      if (!res.ok || !data.token) {
        qs('#pair-err').textContent = data.error || 'Invalid PIN';
        return;
      }
      state.token = data.token;
      localStorage.setItem('jarvis_mobile_token', data.token);
      bootstrap();
    } catch (_) {
      qs('#pair-err').textContent = 'Unable to reach JARVIS server';
    }
  });

  bootstrap();
})();
