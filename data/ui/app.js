/**
 * A.U.R.A. 2.0 — Enhanced Client Controller & 60fps Holographic Visualizer
 */

// Global State
let currentState = 'idle'; // 'idle' | 'listening' | 'thinking' | 'speaking'
let recognition = null;
let isRecognizing = false;
let isVoiceQuery = false;
let isSubmitting = false;
let lastSubmittedQuery = '';
let lastSubmittedTimestamp = 0;
let audioCtx = null;
let voiceMuted = localStorage.getItem('aura_voice_muted') === 'true';
let conversationHistory = [];
let speechFailsafeTimer = null;
let speechSilenceTimer = null;
let speechSessionTranscript = '';

// Initialize on page load
window.addEventListener('DOMContentLoaded', () => {
  initThemeController();
  initCanvasVisualizer();
  initSpeechRecognition();
  initSpeechSynthesisVoices();
  initVoiceMuteState();
  initVoiceDropdownState();
  initGeolocation();
  initNotesBrainUI();
  initBriefingUI();
  initScreenTimeModal();
  loadConversationHistory();
  scrollChatToBottom(false);
  startStatePolling();

  // Ensure scroll is pinned to bottom after initial layout render
  setTimeout(() => scrollChatToBottom(false), 80);
  setTimeout(() => scrollChatToBottom(false), 200);

  // Enter key submission
  const input = document.getElementById('commandInput');
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      submitCommand(false);
    }
  });

  // Voice selector listener with curated 2026 natural profiles
  const voiceSelect = document.getElementById('voiceSelect');
  if (voiceSelect) {
    voiceSelect.addEventListener('change', (e) => {
      const val = e.target.value;
      localStorage.setItem('aura_selected_voice', val);
      syncBackendVoice(val);
      if (!voiceMuted) {
        speakBrowser('Voice updated. Ready when you are.', true);
      }
    });
  }
});

window.addEventListener('load', () => {
  scrollChatToBottom(false);
});

/* ============================================================
   0. Adaptive Dark / Light Monochrome Theme Controller
   ============================================================ */
let lastKnownOsTheme = 'dark';
let orbThemeRebuildHook = null;

function getActiveTheme() {
  return document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
}

function updateThemeToggleButton(theme) {
  const btn = document.getElementById('themeToggleBtn');
  const sunIcon = document.getElementById('themeIconSun');
  const moonIcon = document.getElementById('themeIconMoon');
  const isDark = theme !== 'light';
  if (sunIcon) sunIcon.style.display = isDark ? 'block' : 'none';
  if (moonIcon) moonIcon.style.display = isDark ? 'none' : 'block';
  if (btn) {
    btn.title = isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode';
    btn.setAttribute('aria-label', btn.title);
  }
}

function applyTheme(theme) {
  const normalized = theme === 'light' ? 'light' : 'dark';
  if (document.documentElement.getAttribute('data-theme') !== normalized) {
    document.documentElement.setAttribute('data-theme', normalized);
  }
  updateThemeToggleButton(normalized);
  if (typeof orbThemeRebuildHook === 'function') {
    orbThemeRebuildHook();
  }
}

function syncThemeWithOS(osTheme, forceAuto = false) {
  const normalizedOs = osTheme === 'light' ? 'light' : 'dark';
  const osChanged = normalizedOs !== lastKnownOsTheme;
  lastKnownOsTheme = normalizedOs;

  if (forceAuto) {
    localStorage.removeItem('aura_theme_override');
    applyTheme(normalizedOs);
    return;
  }

  try {
    const ovRaw = localStorage.getItem('aura_theme_override');
    if (ovRaw) {
      const ov = JSON.parse(ovRaw);
      if (ov && ov.osTheme === normalizedOs && (ov.theme === 'dark' || ov.theme === 'light')) {
        applyTheme(ov.theme);
        return;
      }
      // OS switched appearance cleanly: clear previous manual override and follow OS
      localStorage.removeItem('aura_theme_override');
    }
  } catch (e) {
    localStorage.removeItem('aura_theme_override');
  }

  if (osChanged || getActiveTheme() !== normalizedOs) {
    applyTheme(normalizedOs);
  }
}

function setManualTheme(targetTheme) {
  const next = targetTheme === 'light' ? 'light' : 'dark';
  try {
    if (next === lastKnownOsTheme) {
      localStorage.removeItem('aura_theme_override');
    } else {
      localStorage.setItem('aura_theme_override', JSON.stringify({ theme: next, osTheme: lastKnownOsTheme }));
    }
  } catch (e) {}
  applyTheme(next);
}

function toggleThemeMode() {
  const next = getActiveTheme() === 'light' ? 'dark' : 'light';
  setManualTheme(next);
}

function initThemeController() {
  const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  const browserOsTheme = media && !media.matches ? 'light' : 'dark';
  syncThemeWithOS(browserOsTheme, false);

  if (media) {
    const onOsThemeChange = (e) => {
      syncThemeWithOS(e.matches ? 'dark' : 'light', true);
    };
    if (typeof media.addEventListener === 'function') {
      media.addEventListener('change', onOsThemeChange);
    } else if (typeof media.addListener === 'function') {
      media.addListener(onOsThemeChange);
    }
  }

  // Also query macOS defaults/plist backend once on boot for exact OS state
  fetch('/api/theme')
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (data && (data.system_theme === 'dark' || data.system_theme === 'light')) {
        syncThemeWithOS(data.system_theme, false);
      }
    })
    .catch(() => {});
}

/* ============================================================
   1. Sci-Fi Synthetic Chimes (Web Audio API)
   ============================================================ */
function getAudioContext() {
  if (!audioCtx) {
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  }
  if (audioCtx.state === 'suspended') {
    audioCtx.resume();
  }
  return audioCtx;
}

function playChime(type) {
  try {
    const ctx = getAudioContext();
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.connect(gain);
    gain.connect(ctx.destination);

    if (type === 'activate') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(440, now);
      gain.gain.setValueAtTime(0.025, now);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.08);
      osc.start(now);
      osc.stop(now + 0.08);
    } else if (type === 'success') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(520, now);
      gain.gain.setValueAtTime(0.025, now);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.1);
      osc.start(now);
      osc.stop(now + 0.1);
    }
  } catch (e) {}
}

/* ============================================================
   2. Minimalist Monochromatic Acoustic Visualizer (Canvas)
   ============================================================ */
function initCanvasVisualizer() {
  const canvas = document.getElementById('orbCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const cx = canvas.width / 2;
  const cy = canvas.height / 2;
  const baseRadius = Math.min(canvas.width, canvas.height) * 0.27;
  const TAU = Math.PI * 2;
  let time = 0;
  let lastFrame = 0;

  // Pre-render offscreen halo & core radial gradient sprites per theme + state (zero per-frame allocation)
  const spriteCache = {};
  orbThemeRebuildHook = () => {
    Object.keys(spriteCache).forEach((k) => delete spriteCache[k]);
  };
  function buildStateSprites(stateKey, theme) {
    const isLight = theme === 'light';
    const size = canvas.width;
    const haloCanvas = document.createElement('canvas');
    haloCanvas.width = size;
    haloCanvas.height = size;
    const hctx = haloCanvas.getContext('2d');
    const haloR = baseRadius * 1.72;
    const haloGrad = hctx.createRadialGradient(cx, cy, baseRadius * 0.6, cx, cy, haloR);
    if (isLight) {
      const haloAlpha = stateKey === 'listening' ? 0.22 : (stateKey === 'speaking' ? 0.18 : 0.12);
      haloGrad.addColorStop(0, `rgba(9, 9, 11, ${haloAlpha})`);
      haloGrad.addColorStop(1, 'rgba(9, 9, 11, 0)');
    } else {
      const haloAlpha = stateKey === 'listening' ? 0.34 : (stateKey === 'speaking' ? 0.28 : 0.18);
      haloGrad.addColorStop(0, `rgba(255, 255, 255, ${haloAlpha})`);
      haloGrad.addColorStop(1, 'rgba(255, 255, 255, 0)');
    }
    hctx.fillStyle = haloGrad;
    hctx.beginPath();
    hctx.arc(cx, cy, haloR, 0, TAU);
    hctx.fill();

    const coreCanvas = document.createElement('canvas');
    coreCanvas.width = size;
    coreCanvas.height = size;
    const cctx = coreCanvas.getContext('2d');
    const coreGrad = cctx.createRadialGradient(
      cx - baseRadius * 0.2,
      cy - baseRadius * 0.22,
      2,
      cx,
      cy,
      baseRadius
    );
    if (isLight) {
      if (stateKey === 'listening') {
        coreGrad.addColorStop(0, '#52525b');
        coreGrad.addColorStop(0.55, '#18181b');
        coreGrad.addColorStop(1, '#000000');
      } else if (stateKey === 'speaking') {
        coreGrad.addColorStop(0, '#71717a');
        coreGrad.addColorStop(0.55, '#27272a');
        coreGrad.addColorStop(1, '#09090b');
      } else {
        coreGrad.addColorStop(0, '#a1a1aa');
        coreGrad.addColorStop(0.45, '#3f3f46');
        coreGrad.addColorStop(1, '#09090b');
      }
      cctx.fillStyle = coreGrad;
      cctx.beginPath();
      cctx.arc(cx, cy, baseRadius, 0, TAU);
      cctx.fill();
      cctx.strokeStyle = stateKey === 'listening' ? 'rgba(9, 9, 11, 0.9)' : 'rgba(24, 24, 27, 0.45)';
      cctx.lineWidth = 1.6;
      cctx.stroke();
    } else {
      if (stateKey === 'listening') {
        coreGrad.addColorStop(0, '#ffffff');
        coreGrad.addColorStop(0.45, '#d4d4d8');
        coreGrad.addColorStop(1, '#27272a');
      } else if (stateKey === 'speaking') {
        coreGrad.addColorStop(0, '#ffffff');
        coreGrad.addColorStop(0.55, '#a1a1aa');
        coreGrad.addColorStop(1, '#18181b');
      } else if (stateKey === 'thinking') {
        coreGrad.addColorStop(0, '#f4f4f5');
        coreGrad.addColorStop(0.6, '#71717a');
        coreGrad.addColorStop(1, '#111111');
      } else {
        coreGrad.addColorStop(0, '#ffffff');
        coreGrad.addColorStop(0.42, '#a1a1aa');
        coreGrad.addColorStop(0.78, '#27272a');
        coreGrad.addColorStop(1, '#0a0a0a');
      }
      cctx.fillStyle = coreGrad;
      cctx.beginPath();
      cctx.arc(cx, cy, baseRadius, 0, TAU);
      cctx.fill();
      cctx.strokeStyle = stateKey === 'listening' ? 'rgba(255, 255, 255, 0.9)' : 'rgba(255, 255, 255, 0.35)';
      cctx.lineWidth = 1.6;
      cctx.stroke();
    }

    return { haloCanvas, coreCanvas };
  }

  function getSprites(stateKey, theme) {
    const key = `${theme}_${stateKey === 'listening' || stateKey === 'speaking' || stateKey === 'thinking' ? stateKey : 'idle'}`;
    if (!spriteCache[key]) spriteCache[key] = buildStateSprites(stateKey, theme);
    return spriteCache[key];
  }

  let orbRafId = null;

  function render(now = 0) {
    orbRafId = null;
    if (document.hidden) return;
    orbRafId = requestAnimationFrame(render);
    // Cap idle animation cleanly at ~30fps to save GPU/battery; run full 60fps when active
    const minInterval = currentState === 'idle' ? 32 : 16;
    if (now - lastFrame < minInterval) return;
    lastFrame = now;

    ctx.clearRect(0, 0, canvas.width, canvas.height);

    time += currentState === 'idle' ? 0.045 : 0.03;

    const isListening = currentState === 'listening';
    const isThinking = currentState === 'thinking';
    const isSpeaking = currentState === 'speaking';
    const activeTheme = getActiveTheme();
    const isLight = activeTheme === 'light';

    let radius = baseRadius;
    if (isListening) {
      radius = baseRadius + Math.sin(time * 3.5) * (baseRadius * 0.14);
    } else if (isThinking) {
      radius = baseRadius + Math.sin(time * 5) * (baseRadius * 0.08);
    } else if (isSpeaking) {
      radius = baseRadius + Math.sin(time * 4) * (baseRadius * 0.12);
    } else {
      radius = baseRadius + Math.sin(time * 1.8) * (baseRadius * 0.06);
    }

    const scale = radius / baseRadius;
    const drawW = canvas.width * scale;
    const drawH = canvas.height * scale;
    const drawX = cx - drawW * 0.5;
    const drawY = cy - drawH * 0.5;
    const sprites = getSprites(currentState, activeTheme);

    // 0. Monochrome Halo (cached sprite)
    ctx.drawImage(sprites.haloCanvas, drawX, drawY, drawW, drawH);

    // 1. Crisp Outer Ring + Counter-Rotating Arcs
    const ringRgb = isLight ? '9, 9, 11' : '255, 255, 255';
    const midRgb = isLight ? '82, 82, 91' : '212, 212, 216';
    ctx.strokeStyle = `rgba(${ringRgb}, ${isListening ? 0.5 : 0.18})`;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.arc(cx, cy, radius + baseRadius * 0.42, 0, TAU);
    ctx.stroke();

    ctx.lineCap = 'round';
    ctx.lineWidth = 2.4;
    ctx.strokeStyle = `rgba(${ringRgb}, ${isListening ? 0.9 : 0.65})`;
    ctx.beginPath();
    ctx.arc(cx, cy, radius + baseRadius * 0.42, time * 0.9, time * 0.9 + 1.15);
    ctx.stroke();

    ctx.strokeStyle = `rgba(${midRgb}, ${isListening ? 0.65 : 0.35})`;
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.arc(cx, cy, radius + baseRadius * 0.25, -time * 1.2, -time * 1.2 + 0.9);
    ctx.stroke();

    // 2. Secondary Harmonic Waveform or Segmented Orbit
    if (isListening || isSpeaking) {
      ctx.strokeStyle = `rgba(${ringRgb}, 0.5)`;
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      const waveRadius = radius + baseRadius * 0.24;
      for (let a = 0; a <= TAU; a += 0.1) {
        const offset = Math.sin(a * 6 + time * 5) * (isListening ? 4.5 : 3);
        const x = cx + (waveRadius + offset) * Math.cos(a);
        const y = cy + (waveRadius + offset) * Math.sin(a);
        if (a === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.stroke();
    } else if (isThinking) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(time * 2);
      ctx.strokeStyle = `rgba(${ringRgb}, 0.55)`;
      ctx.lineWidth = 2.5;
      ctx.setLineDash([8, 12]);
      ctx.beginPath();
      ctx.arc(0, 0, radius + baseRadius * 0.25, 0, TAU);
      ctx.stroke();
      ctx.restore();
    }

    // 3. Central Monochrome Core Sphere (cached sprite)
    ctx.drawImage(sprites.coreCanvas, drawX, drawY, drawW, drawH);
  }

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && orbRafId === null) {
      lastFrame = 0;
      orbRafId = requestAnimationFrame(render);
    } else if (document.hidden && orbRafId !== null) {
      cancelAnimationFrame(orbRafId);
      orbRafId = null;
    }
  });

  if (!document.hidden) {
    orbRafId = requestAnimationFrame(render);
  }
}

let _orbStateLabelEl = null;
let _statusHintEl = null;
function setAssistantState(state, label) {
  currentState = state;
  if (!_orbStateLabelEl) _orbStateLabelEl = document.getElementById('orbStateLabel');
  if (!_statusHintEl) _statusHintEl = document.getElementById('statusHint');
  if (_orbStateLabelEl) {
    _orbStateLabelEl.textContent = label || state.toUpperCase();
    _orbStateLabelEl.className = `orb-state-tag orb-state-${state}`;
  }
  if (_statusHintEl && state !== 'listening') {
    _statusHintEl.textContent = 'Click orb to speak';
  }
}

/* ============================================================
   2B. High-Accuracy Hardware / Browser Geolocation
   ============================================================ */
function initGeolocation() {
  if (!('geolocation' in navigator)) return;

  navigator.geolocation.getCurrentPosition(
    (pos) => {
      const payload = {
        lat: pos.coords.latitude,
        lon: pos.coords.longitude,
        accuracy: pos.coords.accuracy,
      };
      fetch('/api/location/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
        .then((r) => r.json())
        .then((data) => {
          if (data && data.location && data.location.city) {
            console.log('[AURA] High-accuracy GPS location synchronized:', data.location.city);
          }
        })
        .catch(() => {});
    },
    (err) => {
      console.debug('[AURA] Geolocation prompt dismissed or unavailable, using IP precision fallback:', err.message);
    },
    {
      enableHighAccuracy: true,
      timeout: 8000,
      maximumAge: 60000,
    }
  );
}

/* ============================================================
   3. Neural Speech-to-Text Engine (High-Accuracy Indian English & Phonetic Biasing)
   ============================================================ */
function normalizeSpeechPhonetics(text) {
  if (!text) return '';
  let cleaned = text.trim();

  // Strip leading conversational hesitations & filler noise
  cleaned = cleaned.replace(/^(?:uh+|um+|er+|ah+)[,\.\s]+/gi, '');

  // NIRF variations (often misheard as 'nerve', 'niraf', 'nerf', 'nyrf', 'nafe')
  cleaned = cleaned.replace(/\b(?:nerve|niraf|nerf|nafe|nyrf)\s+(?:rating|ranking|rankings|score|scores|framework|board)\b/gi, 'NIRF ranking');
  cleaned = cleaned.replace(/\b(?:top|highest|best|check|what\s+is\s+(?:the\s+)?)\s+(?:nerve|niraf|nerf)\b/gi, (m) => m.replace(/nerve|niraf|nerf/i, 'NIRF'));
  cleaned = cleaned.replace(/\b(?:nerve|niraf|nerf|nafe|nyrf)\b(?=.*(?:college|university|institute|india|iit|nit|rank|rating|engineering|medical|ranking))/gi, 'NIRF');

  // ResearchGate variations ('uh either research gate', 'either research gate', 'weather research gate', 'reseach gate')
  cleaned = cleaned.replace(/\b(?:either|weather|is\s+there)\s+research\s*gate\b/gi, 'is ResearchGate');
  cleaned = cleaned.replace(/\b(?:reseach\s*gate|research\s+gate)\b/gi, 'ResearchGate');

  // Academic / scientific databases
  cleaned = cleaned.replace(/\b(?:scope\s*us|scopas)\b/gi, 'Scopus');
  cleaned = cleaned.replace(/\b(?:springer\s*nature|springer\s+link)\b/gi, 'Springer');
  cleaned = cleaned.replace(/\bi\s*triple\s*e\b/gi, 'IEEE');
  cleaned = cleaned.replace(/\bpub\s*med\b/gi, 'PubMed');
  cleaned = cleaned.replace(/\bar\s*kive\b/gi, 'arXiv');

  return cleaned.trim();
}

let sttPollTimer = null;
let sttMode = 'offline'; // 'offline' (Apple Speech.framework) | 'browser' (fallback only if offline STT disabled & online)
let micPermissionChecked = false;

function clearSttPollTimer() {
  if (sttPollTimer) {
    clearTimeout(sttPollTimer);
    sttPollTimer = null;
  }
}

function stopSpeechRecognition(notifyBackend = true) {
  const wasOfflineListening = isRecognizing && sttMode === 'offline';
  isRecognizing = false;
  clearSttPollTimer();
  if (speechSilenceTimer) {
    clearTimeout(speechSilenceTimer);
    speechSilenceTimer = null;
  }
  const micBtn = document.getElementById('orbWrapper');
  if (micBtn) micBtn.classList.remove('active');
  if (wasOfflineListening && notifyBackend) {
    fetch('/api/stt/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
  }
  if (recognition) {
    try {
      recognition.stop();
    } catch (e) {
      try {
        recognition.abort();
      } catch (e2) {}
    }
  }
}

function initSpeechRecognition() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    return null;
  }

  try {
    const isSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);
    const rec = new SpeechRecognition();
    rec.continuous = !isSafari;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    const browserLang = navigator.language || 'en-US';
    rec.lang = browserLang.startsWith('en') ? browserLang : 'en-US';

    rec.onstart = () => {
      sttMode = 'browser';
      isRecognizing = true;
      isVoiceQuery = true;
      speechSessionTranscript = '';
      if (speechSilenceTimer) {
        clearTimeout(speechSilenceTimer);
        speechSilenceTimer = null;
      }
      const micBtn = document.getElementById('orbWrapper');
      if (micBtn) micBtn.classList.add('active');
      setAssistantState('listening', 'Listening...');
      const statusHint = document.getElementById('statusHint');
      if (statusHint) statusHint.textContent = 'Click orb to speak';
    };

    rec.onresult = (event) => {
      let finalTranscript = '';
      let interimTranscript = '';
      for (let i = 0; i < event.results.length; ++i) {
        const res = event.results[i];
        const chunk = res[0].transcript;
        if (res.isFinal) finalTranscript += chunk + ' ';
        else interimTranscript += chunk;
      }
      const normalized = normalizeSpeechPhonetics((finalTranscript + interimTranscript).trim());
      speechSessionTranscript = normalized;
      const input = document.getElementById('commandInput');
      if (input && normalized) input.value = normalized;

      if (speechSilenceTimer) clearTimeout(speechSilenceTimer);
      if (normalized.length > 2) {
        speechSilenceTimer = setTimeout(() => {
          if (isRecognizing && !isSubmitting) {
            stopSpeechRecognition(false);
            submitCommand(true);
          }
        }, 1200);
      }
    };

    rec.onerror = (e) => {
      if (e.error === 'no-speech') return;
      stopSpeechRecognition(false);
      let friendlyMsg = '';
      if (e.error === 'not-allowed' || e.error === 'permission-denied') {
        friendlyMsg = 'Microphone access denied. Please allow microphone access under macOS System Settings > Privacy & Security > Microphone.';
      } else if (e.error === 'network') {
        friendlyMsg = 'Offline speech recognition requires Apple Dictation enabled in System Settings > Keyboard > Dictation.';
      } else if (e.error === 'audio-capture') {
        friendlyMsg = 'No audio input detected. Please check your microphone in Mac Sound Settings.';
      } else if (e.error !== 'aborted' && e.error !== 'service-not-allowed') {
        friendlyMsg = `Microphone notice: ${e.error}. You can also type your command below.`;
      }
      if (friendlyMsg) {
        addChatMessage('aura', friendlyMsg);
      }
      setAssistantState('idle', 'Ready to Begin');
    };

    rec.onend = () => {
      isRecognizing = false;
      if (speechSilenceTimer) clearTimeout(speechSilenceTimer);
      const micBtn = document.getElementById('orbWrapper');
      if (micBtn) micBtn.classList.remove('active');
      const input = document.getElementById('commandInput');
      const pendingText = (input ? input.value : speechSessionTranscript || '').trim();
      if (isVoiceQuery && pendingText && !isSubmitting) {
        submitCommand(true);
      } else if (currentState === 'listening') {
        setAssistantState('idle', 'Ready to Begin');
        const statusHint = document.getElementById('statusHint');
        if (statusHint) statusHint.textContent = 'Click orb to speak';
      }
    };

    return rec;
  } catch (err) {
    return null;
  }
}

async function startBrowserFallbackRecognition() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition || !navigator.onLine) return false;
  if (!micPermissionChecked && navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach(t => t.stop());
    micPermissionChecked = true;
  }
  recognition = initSpeechRecognition();
  if (!recognition) return false;
  recognition.start();
  return true;
}

function pollOfflineSttStatus() {
  clearSttPollTimer();
  if (!isRecognizing || sttMode !== 'offline') return;
  sttPollTimer = setTimeout(async () => {
    if (!isRecognizing || sttMode !== 'offline') return;
    try {
      const res = await fetch('/api/stt/status');
      if (!res.ok) {
        pollOfflineSttStatus();
        return;
      }
      const data = await res.json();
      const input = document.getElementById('commandInput');
      const rawText = (data.final || data.partial || '').trim();
      if (rawText) {
        const normalized = normalizeSpeechPhonetics(rawText);
        speechSessionTranscript = normalized;
        if (input && normalized) input.value = normalized;
      }

      if (data.state === 'done') {
        isRecognizing = false;
        const micBtn = document.getElementById('orbWrapper');
        if (micBtn) micBtn.classList.remove('active');
        const pendingText = (input ? input.value : speechSessionTranscript || '').trim();
        if (pendingText && !isSubmitting) {
          submitCommand(true);
        } else {
          setAssistantState('idle', 'Ready to Begin');
          const statusHint = document.getElementById('statusHint');
          if (statusHint) statusHint.textContent = 'Click orb to speak';
        }
        return;
      }

      if (data.state === 'error') {
        isRecognizing = false;
        const micBtn = document.getElementById('orbWrapper');
        if (micBtn) micBtn.classList.remove('active');
        const msg = data.error || 'Offline speech recognition failed.';
        addChatMessage('aura', msg);
        setAssistantState('idle', 'Ready to Begin');
        return;
      }
    } catch (e) {}
    pollOfflineSttStatus();
  }, 120);
}

async function toggleSpeechRecognition() {
  if ('speechSynthesis' in window && window.speechSynthesis.speaking) {
    window.speechSynthesis.cancel();
    if (speechFailsafeTimer) clearTimeout(speechFailsafeTimer);
  }
  if (isSubmitting) return;

  if (isRecognizing) {
    const wasOffline = sttMode === 'offline';
    const input = document.getElementById('commandInput');
    if (wasOffline) {
      isRecognizing = false;
      clearSttPollTimer();
      const micBtn = document.getElementById('orbWrapper');
      if (micBtn) micBtn.classList.remove('active');
      try {
        const res = await fetch('/api/stt/stop', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        });
        if (res.ok) {
          const data = await res.json();
          const finalTxt = normalizeSpeechPhonetics((data.final || speechSessionTranscript || '').trim());
          if (input && finalTxt) input.value = finalTxt;
        }
      } catch (e) {}
    } else {
      stopSpeechRecognition(false);
    }
    const pendingText = (input ? input.value : speechSessionTranscript || '').trim();
    if (pendingText && !isSubmitting) {
      submitCommand(true);
    } else {
      setAssistantState('idle', 'Ready to Begin');
      const statusHint = document.getElementById('statusHint');
      if (statusHint) statusHint.textContent = 'Click orb to speak';
    }
    return;
  }

  // Primary: 100% offline Apple on-device Speech.framework recognizer
  const input = document.getElementById('commandInput');
  if (input) input.value = '';
  speechSessionTranscript = '';
  isVoiceQuery = true;

  try {
    const res = await fetch('/api/stt/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lang: navigator.language || 'en-US' }),
    });
    const data = await res.json();
    if (res.ok && data.success) {
      sttMode = 'offline';
      isRecognizing = true;
      const micBtn = document.getElementById('orbWrapper');
      if (micBtn) micBtn.classList.add('active');
      setAssistantState('listening', 'Listening...');
      const statusHint = document.getElementById('statusHint');
      if (statusHint) statusHint.textContent = 'Click orb to speak';
      pollOfflineSttStatus();
      return;
    }

    // Only fall back to browser STT if macOS on-device dictation isn't enabled AND browser is online
    if ((data.error_code === 'no-on-device' || data.error_code === 'unavailable') && navigator.onLine) {
      if (await startBrowserFallbackRecognition()) return;
    }

    const errMsg = data.message || data.error || 'Could not start offline microphone recognition.';
    addChatMessage('aura', errMsg);
    setAssistantState('idle', 'Ready to Begin');
  } catch (e) {
    console.warn('Offline STT start exception:', e);
    setAssistantState('idle', 'Ready to Begin');
  }
}

/* ============================================================
   4. High-Fidelity Natural Voice Synthesis (2026 Standard)
   ============================================================ */
const CURATED_VOICE_PROFILES = ['standard_us', 'uk_female', 'uk_male', 'in_siri'];

const NOVELTY_VOICE_BLOCKLIST = [
  'albert', 'bad news', 'bahh', 'bells', 'boing', 'bubbles', 'cellos', 'eddy',
  'flo', 'fred', 'good news', 'grandma', 'grandpa', 'jester', 'junior', 'kathy',
  'organ', 'ralph', 'reed', 'rocko', 'sandy', 'shelley', 'superstar', 'trinoids',
  'whisper', 'wobble', 'zarvox', 'hysterical', 'deranged', 'princess', 'bruce', 'agnes',
];

function isCleanVoice(voice) {
  if (!voice || !voice.name) return false;
  const lower = voice.name.toLowerCase();
  return !NOVELTY_VOICE_BLOCKLIST.some((bad) => lower.includes(bad));
}

function resolveCuratedVoice(profileKey) {
  const voices = ('speechSynthesis' in window) ? window.speechSynthesis.getVoices().filter(isCleanVoice) : [];
  if (!voices.length) return null;

  const byExact = (needle) => voices.find((v) => v.name.toLowerCase() === needle.toLowerCase());
  const byMatch = (pred) => voices.find(pred);

  if (profileKey === 'uk_female') {
    return (
      byExact('Google UK English Female') ||
      byMatch((v) => v.lang.startsWith('en-GB') && /sonia|libby|maisie/i.test(v.name) && /natural/i.test(v.name)) ||
      byMatch((v) => v.lang.startsWith('en-GB') && /serena|kate|stephanie|martha/i.test(v.name)) ||
      byMatch((v) => v.lang.startsWith('en-GB') && /female|woman/i.test(v.name)) ||
      byExact('Google US English') ||
      byMatch((v) => v.lang.startsWith('en-GB')) ||
      voices[0]
    );
  }

  if (profileKey === 'uk_male') {
    return (
      byExact('Google UK English Male') ||
      byMatch((v) => v.lang.startsWith('en-GB') && /ryan/i.test(v.name) && /natural/i.test(v.name)) ||
      byMatch((v) => v.lang.startsWith('en-GB') && /daniel/i.test(v.name)) ||
      byExact('Daniel') ||
      byExact('Google US English') ||
      voices[0]
    );
  }

  if (profileKey === 'in_siri') {
    return (
      byMatch((v) => /aman/i.test(v.name) && v.lang.startsWith('en')) ||
      byMatch((v) => v.lang.startsWith('en-IN') && /neerja|prabhat/i.test(v.name) && /natural/i.test(v.name)) ||
      byMatch((v) => /tara|isha|veena/i.test(v.name) && v.lang.startsWith('en')) ||
      byMatch((v) => /rishi/i.test(v.name) && v.lang.startsWith('en')) ||
      byExact('Google US English') ||
      voices[0]
    );
  }

  // Default: 'standard_us' — prioritizes modern 2026 Neural/Cloud US standard voices
  return (
    byExact('Google US English') ||
    byMatch((v) => v.lang.startsWith('en-US') && /aria|jenny|ava|emma|andrew|guy/i.test(v.name) && /natural/i.test(v.name)) ||
    byMatch((v) => v.lang.startsWith('en-US') && /premium|enhanced|siri/i.test(v.name)) ||
    byMatch((v) => /ava|zoe|allison|samantha/i.test(v.name) && v.lang.startsWith('en-US')) ||
    byMatch((v) => v.lang === 'en-US') ||
    byMatch((v) => v.lang.startsWith('en')) ||
    voices[0]
  );
}

function initSpeechSynthesisVoices() {
  if ('speechSynthesis' in window) {
    // Keep only our clean curated 2026 profiles in #voiceSelect (never overwrite with novelty OS voices)
    const warmVoices = () => window.speechSynthesis.getVoices();
    window.speechSynthesis.onvoiceschanged = warmVoices;
    warmVoices();
  }
}

const BACKEND_VOICE_MAP = {
  standard_us: 'Samantha',
  uk_female: 'Moira',
  uk_male: 'Daniel',
  in_siri: 'Aman',
};

function syncBackendVoice(profileKey) {
  fetch('/api/set_voice', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ voice: BACKEND_VOICE_MAP[profileKey] || 'Samantha' }),
  }).catch(() => {});
}

function initVoiceDropdownState() {
  const select = document.getElementById('voiceSelect');
  if (!select) return;
  const saved = localStorage.getItem('aura_selected_voice');
  if (saved && CURATED_VOICE_PROFILES.includes(saved)) {
    select.value = saved;
  } else {
    select.value = 'standard_us';
    localStorage.setItem('aura_selected_voice', 'standard_us');
  }
  syncBackendVoice(select.value);
}

function cleanTextForSpeech(rawText) {
  return String(rawText || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/https?:\/\/\S+/g, '')
    .replace(/[*#_~>]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function initVoiceMuteState() {
  const btn = document.getElementById('voiceMuteBtn');
  const icon = document.getElementById('voiceMuteIcon');
  const label = document.getElementById('voiceMuteLabel');

  if (voiceMuted) {
    if (btn) btn.classList.add('muted');
    if (icon) icon.innerText = '🔇';
    if (label) label.innerText = 'Voice Off';
  } else {
    if (btn) btn.classList.remove('muted');
    if (icon) icon.innerText = '🔊';
    if (label) label.innerText = 'Voice On';
  }
}

function toggleVoiceOutput() {
  voiceMuted = !voiceMuted;
  localStorage.setItem('aura_voice_muted', voiceMuted);
  initVoiceMuteState();
  if (voiceMuted) {
    speechSessionSeq += 1;
    clearSpeechTimers();
    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
    setAssistantState('idle', 'Ready to Begin');
  }
}

let chromeKeepAliveInterval = null;
let speechStartWatchdog = null;
let speechQueueTimer = null;
let speechSessionSeq = 0;

function clearSpeechTimers() {
  if (speechFailsafeTimer) {
    clearTimeout(speechFailsafeTimer);
    speechFailsafeTimer = null;
  }
  if (speechStartWatchdog) {
    clearTimeout(speechStartWatchdog);
    speechStartWatchdog = null;
  }
  if (speechQueueTimer) {
    clearTimeout(speechQueueTimer);
    speechQueueTimer = null;
  }
  if (chromeKeepAliveInterval) {
    clearInterval(chromeKeepAliveInterval);
    chromeKeepAliveInterval = null;
  }
}

function speakViaBackend(spokenText, sessionId) {
  if (!spokenText || sessionId !== speechSessionSeq) return;
  setAssistantState('speaking', 'Speaking...');
  fetch('/api/speak', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: spokenText, interrupt: true }),
  })
    .then(() => {
      if (sessionId !== speechSessionSeq) return;
      const estMs = Math.min(25000, Math.max(1800, spokenText.length * 65));
      speechFailsafeTimer = setTimeout(() => {
        if (sessionId === speechSessionSeq && currentState === 'speaking') {
          setAssistantState('idle', 'Ready to Begin');
        }
      }, estMs);
    })
    .catch(() => {
      if (sessionId === speechSessionSeq) {
        setAssistantState('idle', 'Ready to Begin');
      }
    });
}

function speakBrowser(text, isDirectClick = false) {
  // CRITICAL: Stop microphone to prevent audio feedback loop
  // (speakers feeding into mic and generating infinite duplicate queries)
  stopSpeechRecognition();

  const spokenText = cleanTextForSpeech(text);
  if (!spokenText || (!isDirectClick && voiceMuted)) {
    setAssistantState('idle', 'Ready to Begin');
    return;
  }

  speechSessionSeq += 1;
  const sessionId = speechSessionSeq;
  clearSpeechTimers();

  if (!('speechSynthesis' in window)) {
    speakViaBackend(spokenText, sessionId);
    return;
  }

  const wasSpeaking = window.speechSynthesis.speaking || window.speechSynthesis.pending;
  window.speechSynthesis.cancel();
  if (window.speechSynthesis.paused) {
    window.speechSynthesis.resume();
  }

  const voices = window.speechSynthesis.getVoices();
  const select = document.getElementById('voiceSelect');
  const selectedProfile = (select && CURATED_VOICE_PROFILES.includes(select.value)) ? select.value : 'standard_us';
  let match = resolveCuratedVoice(selectedProfile);
  // Avoid Chrome cloud voices when offline so playback never stalls silently
  if (!navigator.onLine && match && match.localService === false) {
    match = voices.find((v) => v.localService && v.lang.startsWith('en')) || match;
  }

  if (!voices.length && !match) {
    speakViaBackend(spokenText, sessionId);
    return;
  }

  const startUtterance = () => {
    if (sessionId !== speechSessionSeq) return;
    const utterance = new SpeechSynthesisUtterance(spokenText);
    if (match) {
      utterance.voice = match;
      if (match.lang) utterance.lang = match.lang;
    }
    utterance.rate = 0.98;
    utterance.pitch = 1.0;

    let started = false;
    let fellBack = false;
    const triggerFallback = () => {
      if (fellBack || sessionId !== speechSessionSeq) return;
      fellBack = true;
      clearSpeechTimers();
      window.speechSynthesis.cancel();
      speakViaBackend(spokenText, sessionId);
    };

    speechStartWatchdog = setTimeout(() => {
      if (!started && sessionId === speechSessionSeq) {
        triggerFallback();
      }
    }, 700);

    utterance.onstart = () => {
      if (sessionId !== speechSessionSeq) return;
      started = true;
      if (speechStartWatchdog) {
        clearTimeout(speechStartWatchdog);
        speechStartWatchdog = null;
      }
      stopSpeechRecognition();
      setAssistantState('speaking', 'Speaking...');
      // Prevent Chrome cloud TTS ~15s silent pause bug cleanly on longer responses
      chromeKeepAliveInterval = setInterval(() => {
        if (window.speechSynthesis.speaking && !window.speechSynthesis.paused) {
          window.speechSynthesis.pause();
          window.speechSynthesis.resume();
        }
      }, 10000);
      const estMs = Math.max(10000, spokenText.length * 85);
      speechFailsafeTimer = setTimeout(() => {
        clearSpeechTimers();
        if (sessionId === speechSessionSeq && currentState === 'speaking') {
          setAssistantState('idle', 'Ready to Begin');
        }
      }, estMs);
    };

    utterance.onend = () => {
      if (sessionId !== speechSessionSeq || fellBack) return;
      clearSpeechTimers();
      setAssistantState('idle', 'Ready to Begin');
    };

    utterance.onerror = () => {
      if (sessionId !== speechSessionSeq || fellBack) return;
      if (!started && isDirectClick) {
        triggerFallback();
        return;
      }
      clearSpeechTimers();
      setAssistantState('idle', 'Ready to Begin');
    };

    window.speechSynthesis.speak(utterance);
  };

  if (wasSpeaking) {
    speechQueueTimer = setTimeout(startUtterance, 40);
  } else {
    startUtterance();
  }
}

/* ============================================================
   5. Action & Command Execution
   ============================================================ */
async function submitCommand(fromVoice = false) {
  const input = document.getElementById('commandInput');
  const text = (input ? input.value : '').trim();
  if (!text) return;

  // Concurrency Guard: ignore duplicate concurrent submissions
  if (isSubmitting) {
    console.log('[AURA] Submission already in-flight, ignoring duplicate call');
    return;
  }

  // Duplicate Voice Guard: ignore identical voice query sent within 2.5 seconds
  const now = Date.now();
  if (fromVoice && text.toLowerCase() === lastSubmittedQuery.toLowerCase() && (now - lastSubmittedTimestamp < 2500)) {
    console.log('[AURA] Duplicate voice query rejected:', text);
    if (input) input.value = '';
    return;
  }

  // Ensure microphone is stopped as soon as command begins processing
  stopSpeechRecognition();

  isSubmitting = true;
  lastSubmittedQuery = text;
  lastSubmittedTimestamp = now;

  input.value = '';
  addChatMessage('user', text);
  setAssistantState('thinking', 'Processing...');

  try {
    const res = await fetch('/api/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    const data = await res.json();

    playChime('success');
    addChatMessage('aura', data.message, data.intent);

    if (data.ui_theme === 'dark' || data.ui_theme === 'light') {
      if (data.ui_theme_auto) {
        syncThemeWithOS(data.ui_theme, true);
      } else {
        setManualTheme(data.ui_theme);
      }
    }

    if (data.ui_action === 'open_restart_studio' && typeof openRestartStudio === 'function') {
      openRestartStudio();
    } else if (data.ui_action === 'open_briefing') {
      openBriefingModal();
    } else if (data.ui_action === 'open_notes') {
      openNotesModal();
    } else if (data.ui_action === 'open_screentime') {
      openScreenTimeModal();
    }

    const autoSpeak = localStorage.getItem('aura_auto_speak') === 'true';
    if (fromVoice || isVoiceQuery || autoSpeak) {
      speakBrowser(data.message);
    } else {
      setAssistantState('idle', 'Ready to Begin');
    }
    pollState();
  } catch (err) {
    console.error('Command query error:', err);
    addChatMessage('aura', 'Sorry, I encountered an issue executing that command.');
    setAssistantState('idle', 'Ready to Begin');
  } finally {
    isSubmitting = false;
    isVoiceQuery = false;
  }
}

async function triggerRoutine(routineName) {
  setAssistantState('thinking', 'Activating Routine...');
  playChime('activate');

  try {
    const res = await fetch('/api/routine', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ routine: routineName }),
    });
    const data = await res.json();

    playChime('success');
    addChatMessage('aura', data.message, `routine_${routineName}`);
    setAssistantState('idle', 'Ready to Begin');
    pollState();
  } catch (err) {
    addChatMessage('aura', `Failed to activate routine: ${err}`);
    setAssistantState('idle', 'Ready to Begin');
  }
}

async function cancelRoutine(routineName) {
  try {
    const res = await fetch('/api/routine/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ routine: routineName }),
    });
    const data = await res.json();
    addChatMessage('aura', data.message, 'routine_cancel');
    setAssistantState('idle', 'Ready to Begin');
    pollState();
  } catch (e) {}
}

async function startFocusSession(minutes = 25) {
  try {
    const res = await fetch('/api/pomodoro/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ work_minutes: minutes, break_minutes: 5, cycles: 4 }),
    });
    if (res.ok) {
      const data = await res.json();
      if (data && data.message) {
        addChatMessage('aura', data.message, 'pomodoro');
        speakBrowser(data.message);
      }
      pollState();
    }
  } catch (e) {}
}

let activeCancelTarget = null;

async function cancelActiveFocusOrTimer() {
  if (activeCancelTarget && activeCancelTarget.type === 'timer' && activeCancelTarget.id) {
    await deleteTimer(activeCancelTarget.id);
    return;
  }
  await cancelPomodoro();
}

async function cancelPomodoro() {
  try {
    const res = await fetch('/api/pomodoro/cancel', { method: 'POST' });
    const data = await res.json();
    addChatMessage('aura', data.message, 'pomodoro');
    speakBrowser(data.message);
    pollState();
  } catch (e) {}
}

async function deleteTimer(timerId) {
  try {
    const res = await fetch('/api/timer/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ timer_id: timerId }),
    });
    const data = await res.json();
    addChatMessage('aura', data.message, 'timer');
    pollState();
  } catch (e) {}
}

async function clearAllTimers() {
  try {
    const res = await fetch('/api/timer/clear_all', { method: 'POST' });
    const data = await res.json();
    addChatMessage('aura', data.message, 'timer');
    pollState();
  } catch (e) {}
}

/* ============================================================
   6. Chat Stream UI & Persistent Conversation
   ============================================================ */
function escapeHtmlRaw(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function escapeHtml(str) {
  return escapeHtmlRaw(str).replace(/\n/g, '<br>');
}

function formatInlineMarkdown(raw) {
  const inlineCode = [];
  let s = escapeHtmlRaw(raw).replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = inlineCode.length;
    inlineCode.push(`<code class="aura-inline-code">${code}</code>`);
    return `\uE002IC_${idx}\uE003`;
  });
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/__([^_\n]+)__/g, '<strong>$1</strong>');
  return s.replace(/\uE002IC_(\d+)\uE003/g, (_, i) => inlineCode[Number(i)] || '');
}

function formatAuraMarkdown(text) {
  const codeBlocks = [];
  const normalized = String(text || '').replace(/\r\n/g, '\n');
  const tokenized = normalized.replace(/```([a-zA-Z0-9_+\-]*)\n?([\s\S]*?)(?:```|$)/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    const cleanLang = (lang || '').replace(/[^a-zA-Z0-9_+\-]/g, '');
    const hdr = cleanLang ? `<div class="aura-code-lang">${escapeHtmlRaw(cleanLang)}</div>` : '';
    const trimmed = code.replace(/\n$/, '');
    codeBlocks.push(`<div class="aura-code-wrap">${hdr}<pre class="aura-code-block"><code>${escapeHtmlRaw(trimmed)}</code></pre></div>`);
    return `\n\uE000CODE_${idx}\uE001\n`;
  });

  const out = [];
  let inList = false;
  let needBreak = false;

  const closeList = () => {
    if (inList) {
      out.push('</ul>');
      inList = false;
    }
  };

  for (const line of tokenized.split('\n')) {
    const blockMatch = line.match(/^\uE000CODE_(\d+)\uE001$/);
    if (blockMatch) {
      closeList();
      needBreak = false;
      out.push(codeBlocks[Number(blockMatch[1])] || '');
      continue;
    }
    const headingMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      closeList();
      needBreak = false;
      const lvl = Math.min(headingMatch[1].length, 4);
      out.push(`<div class="aura-md-h aura-md-h${lvl}">${formatInlineMarkdown(headingMatch[2])}</div>`);
      continue;
    }
    const bulletMatch = line.match(/^\s*(?:[-*•])\s+(.+)$/);
    if (bulletMatch) {
      if (!inList) {
        out.push('<ul class="aura-md-list">');
        inList = true;
      }
      needBreak = false;
      out.push(`<li>${formatInlineMarkdown(bulletMatch[1])}</li>`);
      continue;
    }
    if (/^---+$/.test(line.trim())) {
      closeList();
      needBreak = false;
      out.push('<hr class="aura-md-hr">');
      continue;
    }
    closeList();
    if (!line.trim()) {
      if (out.length > 0 && !needBreak) {
        out.push('<div class="aura-md-gap"></div>');
        needBreak = true;
      }
      continue;
    }
    if (needBreak === false && out.length > 0) {
      const prev = out[out.length - 1];
      if (!prev.endsWith('</div>') && !prev.endsWith('</ul>') && !prev.endsWith('<hr class="aura-md-hr">')) {
        out.push('<br>');
      }
    }
    needBreak = false;
    out.push(formatInlineMarkdown(line));
  }
  closeList();
  return out.join('');
}

function scrollChatToBottom(smooth = false) {
  const feed = document.getElementById('chatFeed');
  if (!feed) return;
  if (smooth) {
    feed.scrollTo({ top: feed.scrollHeight, behavior: 'smooth' });
  } else {
    feed.scrollTop = feed.scrollHeight;
  }
}

function loadConversationHistory() {
  try {
    const stored = localStorage.getItem('aura_conversation_history');
    if (stored) {
      conversationHistory = JSON.parse(stored);
      const feed = document.getElementById('chatFeed');
      if (conversationHistory.length > 0 && feed) {
        feed.innerHTML = '';
        const frag = document.createDocumentFragment();
        const slice = conversationHistory.slice(-40);
        slice.forEach((item) => {
          renderChatCard(item.sender, item.text, item.intent, item.timestamp, false, frag);
        });
        feed.appendChild(frag);
        scrollChatToBottom(false);
        requestAnimationFrame(() => scrollChatToBottom(false));
        setTimeout(() => scrollChatToBottom(false), 60);
      }
    }
  } catch (e) {}
}

function addChatMessage(sender, text, intent = null) {
  const ts = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  conversationHistory.push({ sender, text, intent, timestamp: ts });
  if (conversationHistory.length > 40) conversationHistory.shift();

  try {
    localStorage.setItem('aura_conversation_history', JSON.stringify(conversationHistory));
  } catch (e) {}

  renderChatCard(sender, text, intent, ts, true);
}

function renderChatCard(sender, text, intent, timestamp, autoScroll, targetContainer = null) {
  const feed = document.getElementById('chatFeed');
  const container = targetContainer || feed;
  if (!container) return;

  if (!targetContainer) {
    while (feed.children.length >= 40) {
      feed.removeChild(feed.firstElementChild);
    }
  }

  const card = document.createElement('div');
  card.className = `message-card ${sender === 'user' ? 'message-user' : 'message-aura'}`;

  const badgeHtml = intent ? `<div class="msg-tag">${escapeHtml(intent.toUpperCase().replace(/_/g, ' '))}</div>` : '';
  const speakBtnHtml = sender !== 'user'
    ? `<button type="button" class="msg-speak-btn" title="Listen to response" aria-label="Listen to response">🔊</button>`
    : '';

  card.innerHTML = `
    <div class="msg-avatar">${sender === 'user' ? 'U' : 'A'}</div>
    <div class="msg-content">
      <div class="msg-header">
        <span class="msg-name">${sender === 'user' ? 'You' : 'AURA'}</span>
        <span class="msg-time">${escapeHtml(timestamp || 'Now')}</span>
        ${speakBtnHtml}
      </div>
      <div class="msg-text">${sender === 'user' ? escapeHtml(text) : formatAuraMarkdown(text)}</div>
      ${badgeHtml}
    </div>
  `;

  const speakBtn = card.querySelector('.msg-speak-btn');
  if (speakBtn) {
    speakBtn.addEventListener('click', () => speakBrowser(text, true));
  }

  container.appendChild(card);
  if (autoScroll && !targetContainer) {
    scrollChatToBottom(true);
  }
}

function clearChat() {
  conversationHistory = [];
  try {
    localStorage.removeItem('aura_conversation_history');
    fetch('/api/history/clear', { method: 'POST' }).catch(() => {});
  } catch (e) {}

  if (typeof renderNotesDocuments === 'function') {
    pendingNotesFiles = [];
    renderNotesDocuments([]);
  }

  const feed = document.getElementById('chatFeed');
  if (!feed) return;
  feed.innerHTML = `
    <div class="message-card message-aura">
      <div class="msg-avatar">A</div>
      <div class="msg-content">
        <div class="msg-header">
          <span class="msg-name">AURA</span>
          <span class="msg-time">Cleared</span>
        </div>
        <div class="msg-text">Conversation cleared. Ready for your command.</div>
      </div>
    </div>
  `;
}

/* ============================================================
   7. Adaptive Low-CPU State Synchronization Polling
   ============================================================ */
let pollTimerId = null;
let lastTimersSig = '';
let hasActiveWork = false;

async function pollState() {
  if (document.hidden) return;
  try {
    const res = await fetch('/api/state');
    if (res.ok) {
      const state = await res.json();
      updateStateUI(state);
    }
  } catch (e) {}
}

function scheduleNextPoll() {
  if (pollTimerId) clearTimeout(pollTimerId);
  if (document.hidden) return;
  const delayMs = hasActiveWork ? 1000 : (typeof document.hasFocus === 'function' && !document.hasFocus() ? 8000 : 4000);
  pollTimerId = setTimeout(async () => {
    await pollState();
    scheduleNextPoll();
  }, delayMs);
}

function startStatePolling() {
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      pollState().then(scheduleNextPoll);
    } else if (pollTimerId) {
      clearTimeout(pollTimerId);
      pollTimerId = null;
    }
  });
  pollState().then(scheduleNextPoll);
}

let lastScreenTimeSig = '';
let _uiEls = null;
function _getStateEls() {
  if (!_uiEls) {
    _uiEls = {
      pomoTime: document.getElementById('pomoTimeRemaining'),
      pomoMeta: document.getElementById('pomoMeta'),
      pomoProgress: document.getElementById('pomoProgress'),
      pomoBadge: document.getElementById('pomoPhaseBadge'),
      cancelBtn: document.getElementById('cancelPomoBtn'),
      startPomo25Btn: document.getElementById('startPomo25Btn'),
      startPomo50Btn: document.getElementById('startPomo50Btn'),
      timersList: document.getElementById('timersList'),
      clearAllBtn: document.getElementById('clearAllTimersBtn'),
      cardStudy: document.getElementById('cardStudy'),
      btnStartStudy: document.getElementById('btnStartStudy'),
      btnCancelStudy: document.getElementById('btnCancelStudy'),
      cardCoding: document.getElementById('cardCoding'),
      btnStartCoding: document.getElementById('btnStartCoding'),
      btnCancelCoding: document.getElementById('btnCancelCoding'),
      stTotalDisplay: document.getElementById('stTotalDisplay'),
      stStatusDot: document.getElementById('stStatusDot'),
      stStatusBadge: document.getElementById('stStatusBadge'),
      stStreakVal: document.getElementById('stStreakVal'),
      stSwitchesVal: document.getElementById('stSwitchesVal'),
      stIdleVal: document.getElementById('stIdleVal'),
    };
  }
  return _uiEls;
}

function formatCompactDur(secs) {
  const s = Math.max(0, Math.floor(secs || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m`;
  return `${s}s`;
}

function formatClockHMS(secs) {
  const total = Math.max(0, Math.floor(secs || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${h < 10 ? '0' : ''}${h}:${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`;
}

let latestScreenTimeData = null;

function formatDetailedAppDur(secs) {
  const s = Math.max(0, Math.floor(secs || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const remS = s % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${remS}s`;
  return `${remS}s`;
}

function updateScreenTimeUI(st, els) {
  if (!st || !els.stTotalDisplay) return;
  latestScreenTimeData = st;
  const appLen = (st.all_apps || st.top_apps || []).length;
  const sig = `${st.active_seconds}:${st.idle_seconds}:${st.switches}:${st.status}:${st.longest_streak_seconds}:${appLen}`;
  if (sig === lastScreenTimeSig) return;
  lastScreenTimeSig = sig;

  const isIdle = st.status === 'idle';
  els.stTotalDisplay.textContent = formatClockHMS(st.active_seconds);
  if (els.stStatusDot) els.stStatusDot.classList.toggle('idle', isIdle);
  if (els.stStatusBadge) {
    els.stStatusBadge.textContent = isIdle ? 'IDLE' : 'ACTIVE';
    els.stStatusBadge.classList.toggle('idle', isIdle);
  }
  if (els.stStreakVal) els.stStreakVal.textContent = formatCompactDur(st.longest_streak_seconds);
  if (els.stSwitchesVal) els.stSwitchesVal.textContent = String(st.switches || 0);
  if (els.stIdleVal) els.stIdleVal.textContent = formatCompactDur(st.idle_seconds);

  const stModal = document.getElementById('screenTimeModal');
  if (stModal && stModal.style.display === 'flex') {
    renderScreenTimeModal(st);
  }
}

function formatCountdownClock(secs) {
  const total = Math.max(0, Math.floor(secs || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) {
    return `${h < 10 ? '0' : ''}${h}:${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`;
  }
  return `${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`;
}

let lastSeenAlertId = null;

function updateStateUI(state) {
  const els = _getStateEls();
  const alerts = state.alerts || [];
  if (lastSeenAlertId === null) {
    lastSeenAlertId = alerts.length > 0 ? Math.max(...alerts.map(a => Number(a.id) || 0)) : 0;
  } else {
    for (const al of alerts) {
      const alId = Number(al.id) || 0;
      if (alId > lastSeenAlertId) {
        lastSeenAlertId = alId;
        playChime('success');
        addChatMessage('aura', al.message, String(al.title || 'alert').toLowerCase().replace(/\s+/g, '_'));
        if (localStorage.getItem('aura_auto_speak') === 'true') {
          speakBrowser(al.message, true);
        }
      }
    }
  }

  const pomo = state.active_pomodoro;
  const isPomoRunning = Boolean(pomo && (pomo.status === 'running' || pomo.phase));
  const timers = state.active_timers || [];
  hasActiveWork = isPomoRunning || timers.length > 0;

  const activeRoutine = state.active_routine;
  const isStudy = isPomoRunning && activeRoutine === 'study_mode';
  const isCoding = isPomoRunning && activeRoutine === 'coding_mode';

  let inlineTimers = [];
  if (isPomoRunning) {
    activeCancelTarget = { type: 'pomodoro' };
    const tStr = formatCountdownClock(pomo.remaining_seconds);
    const routineLabel = isStudy ? 'Study Mode · ' : (isCoding ? 'Coding Mode · ' : '');
    const mStr = `${routineLabel}Cycle ${pomo.current_cycle} of ${pomo.total_cycles}`;
    const wStr = `${Math.round(pomo.progress * 100)}%`;
    const bStr = `${pomo.phase.toUpperCase()} PHASE`;
    if (els.pomoTime && els.pomoTime.textContent !== tStr) els.pomoTime.textContent = tStr;
    if (els.pomoMeta && els.pomoMeta.textContent !== mStr) els.pomoMeta.textContent = mStr;
    if (els.pomoProgress && els.pomoProgress.style.width !== wStr) els.pomoProgress.style.width = wStr;
    if (els.pomoBadge && els.pomoBadge.textContent !== bStr) els.pomoBadge.textContent = bStr;
    if (els.cancelBtn) els.cancelBtn.style.display = 'block';
    if (els.startPomo25Btn) els.startPomo25Btn.style.display = 'none';
    if (els.startPomo50Btn) els.startPomo50Btn.style.display = 'none';
    inlineTimers = timers;
  } else if (timers.length > 0) {
    const primary = timers[0];
    activeCancelTarget = { type: 'timer', id: primary.id };
    const tStr = formatCountdownClock(primary.remaining);
    const mStr = timers.length > 1
      ? `${primary.label || 'Timer'} (+${timers.length - 1} more)`
      : `${primary.label || 'Active Timer'}`;
    const wStr = `${Math.round((primary.progress || 0) * 100)}%`;
    const bStr = timers.length > 1 ? `${timers.length} TIMERS` : 'TIMER ACTIVE';
    if (els.pomoTime && els.pomoTime.textContent !== tStr) els.pomoTime.textContent = tStr;
    if (els.pomoMeta && els.pomoMeta.textContent !== mStr) els.pomoMeta.textContent = mStr;
    if (els.pomoProgress && els.pomoProgress.style.width !== wStr) els.pomoProgress.style.width = wStr;
    if (els.pomoBadge && els.pomoBadge.textContent !== bStr) els.pomoBadge.textContent = bStr;
    if (els.cancelBtn) els.cancelBtn.style.display = 'block';
    if (els.startPomo25Btn) els.startPomo25Btn.style.display = 'none';
    if (els.startPomo50Btn) els.startPomo50Btn.style.display = 'none';
    inlineTimers = timers.slice(1);
  } else {
    activeCancelTarget = null;
    if (els.pomoTime && els.pomoTime.textContent !== '00:00') els.pomoTime.textContent = '00:00';
    if (els.pomoMeta && els.pomoMeta.textContent !== 'No active session or timer') els.pomoMeta.textContent = 'No active session or timer';
    if (els.pomoProgress && els.pomoProgress.style.width !== '0%') els.pomoProgress.style.width = '0%';
    if (els.pomoBadge && els.pomoBadge.textContent !== 'IDLE') els.pomoBadge.textContent = 'IDLE';
    if (els.cancelBtn) els.cancelBtn.style.display = 'none';
    if (els.startPomo25Btn) els.startPomo25Btn.style.display = 'block';
    if (els.startPomo50Btn) els.startPomo50Btn.style.display = 'block';
  }

  if (els.clearAllBtn) {
    els.clearAllBtn.style.display = timers.length > 1 ? 'inline-block' : 'none';
  }

  const sig = inlineTimers.length === 0 ? 'empty' : inlineTimers.map(t => `${t.id}:${t.remaining}`).join('|');
  if (sig !== lastTimersSig) {
    lastTimersSig = sig;
    if (els.timersList) {
      if (inlineTimers.length > 0) {
        els.timersList.style.display = 'flex';
        els.timersList.innerHTML = inlineTimers.map(t => {
          const m = Math.floor(t.remaining / 60);
          const s = t.remaining % 60;
          return `
            <span class="timer-inline-chip">
              <span>${escapeHtml(t.label)} · ${m}m ${s}s</span>
              <button type="button" class="timer-chip-cancel" onclick="deleteTimer('${escapeHtml(t.id)}')" title="Cancel timer">×</button>
            </span>
          `;
        }).join('');
      } else {
        els.timersList.style.display = 'none';
        els.timersList.innerHTML = '';
      }
    }
  }

  // Study & Coding Mode button synchronization
  if (els.cardStudy) els.cardStudy.classList.toggle('routine-active', Boolean(isStudy));
  if (els.btnStartStudy) els.btnStartStudy.style.display = isStudy ? 'none' : 'block';
  if (els.btnCancelStudy) els.btnCancelStudy.style.display = isStudy ? 'block' : 'none';

  if (els.cardCoding) els.cardCoding.classList.toggle('routine-active', Boolean(isCoding));
  if (els.btnStartCoding) els.btnStartCoding.style.display = isCoding ? 'none' : 'block';
  if (els.btnCancelCoding) els.btnCancelCoding.style.display = isCoding ? 'block' : 'none';

  if (state.screen_time) {
    updateScreenTimeUI(state.screen_time, els);
  }

  if (state.system_theme === 'dark' || state.system_theme === 'light') {
    syncThemeWithOS(state.system_theme, false);
  }
}

/* ============================================================
   8. Feature 4: Offline Notes & PDF Second Brain + Viva Quizzer
   ============================================================ */
let cachedNotesDocs = [];

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  const parts = [];
  for (let i = 0; i < bytes.length; i += chunkSize) {
    parts.push(String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize)));
  }
  return btoa(parts.join(''));
}

let pendingNotesFiles = [];

function stageNotesFiles(fileList) {
  pendingNotesFiles = Array.from(fileList || []);
  const statusEl = document.getElementById('notesUploadStatus');
  if (!statusEl) return;
  if (pendingNotesFiles.length === 0) {
    statusEl.textContent = 'Click to select PDF, Image, Word, Excel, Slides, or Text files';
  } else if (pendingNotesFiles.length === 1) {
    statusEl.textContent = pendingNotesFiles[0].name;
  } else {
    statusEl.textContent = `${pendingNotesFiles.length} files selected: ${pendingNotesFiles.map(f => f.name).join(', ')}`;
  }
}

async function uploadSelectedNotes() {
  if (!pendingNotesFiles.length) {
    const input = document.getElementById('notesFileInput');
    if (input) input.click();
    return;
  }
  const filesToUpload = [...pendingNotesFiles];
  pendingNotesFiles = [];
  const ok = await uploadNotesFiles(filesToUpload);
  if (ok) {
    setTimeout(() => {
      closeNotesModal();
      const statusEl = document.getElementById('notesUploadStatus');
      if (statusEl) statusEl.textContent = 'Click to select PDF, Image, Word, Excel, Slides, or Text files';
    }, 450);
  }
}

function initNotesBrainUI() {
  const fileInput = document.getElementById('notesFileInput');
  const dropzone = document.getElementById('notesDropzone');
  const modal = document.getElementById('notesBrainModal');

  if (fileInput) {
    fileInput.addEventListener('change', (e) => {
      if (e.target.files && e.target.files.length) {
        stageNotesFiles(e.target.files);
        e.target.value = '';
      }
    });
  }

  if (dropzone) {
    dropzone.addEventListener('dragover', (e) => {
      e.preventDefault();
      dropzone.classList.add('drag-over');
    });
    dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag-over'));
    dropzone.addEventListener('drop', (e) => {
      e.preventDefault();
      dropzone.classList.remove('drag-over');
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        stageNotesFiles(e.dataTransfer.files);
      }
    });
  }

  if (modal) {
    modal.addEventListener('click', (e) => {
      if (e.target === modal) closeNotesModal();
    });
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      const nb = document.getElementById('notesBrainModal');
      const bm = document.getElementById('briefingModal');
      const sm = document.getElementById('screenTimeModal');
      if (nb && nb.style.display === 'flex') closeNotesModal();
      if (bm && bm.style.display === 'flex') closeBriefingModal();
      if (sm && sm.style.display === 'flex') closeScreenTimeModal();
    }
  });

  loadNotesDocuments();
}

function openNotesModal() {
  const modal = document.getElementById('notesBrainModal');
  if (!modal) return;
  modal.style.display = 'flex';
  modal.setAttribute('aria-hidden', 'false');
  loadNotesDocuments();
}

function closeNotesModal() {
  const modal = document.getElementById('notesBrainModal');
  if (!modal) return;
  modal.style.display = 'none';
  modal.setAttribute('aria-hidden', 'true');
}

function renderNotesDocuments(docs) {
  cachedNotesDocs = Array.isArray(docs) ? docs : [];
  const pill = document.getElementById('notesCountPill');
  if (pill) {
    if (cachedNotesDocs.length > 0) {
      pill.style.display = 'inline-block';
      pill.textContent = String(cachedNotesDocs.length);
    } else {
      pill.style.display = 'none';
      pill.textContent = '0';
    }
  }

  const listEl = document.getElementById('notesDocsList');
  const clearBtn = document.getElementById('clearNotesBtn');
  if (clearBtn) {
    clearBtn.style.display = cachedNotesDocs.length > 0 ? 'inline-flex' : 'none';
  }
  if (listEl) {
    if (cachedNotesDocs.length === 0) {
      listEl.innerHTML = '';
    } else {
      listEl.innerHTML = cachedNotesDocs.map(d => `
        <span class="notes-doc-chip" title="${escapeHtml(d.filename)}">
          <span>${escapeHtml(d.filename)}</span>
          <button type="button" class="notes-doc-del" onclick="deleteNoteDoc(${Number(d.id)})" title="Remove file">×</button>
        </span>
      `).join('');
    }
  }
}

async function loadNotesDocuments() {
  try {
    const res = await fetch('/api/notes');
    if (res.ok) {
      const data = await res.json();
      renderNotesDocuments(data.documents || []);
    }
  } catch (e) {}
}

async function uploadNotesFiles(fileList) {
  const statusEl = document.getElementById('notesUploadStatus');
  const uploadBtn = document.getElementById('notesUploadBtn');
  const files = Array.from(fileList || []);
  let allOk = true;
  if (uploadBtn) uploadBtn.disabled = true;
  try {
    for (const file of files) {
      if (statusEl) statusEl.textContent = `Uploading ${file.name}...`;
      try {
        const buf = await file.arrayBuffer();
        const b64 = arrayBufferToBase64(buf);
        const res = await fetch('/api/notes/upload', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ filename: file.name, content_base64: b64 }),
        });
        const data = await res.json();
        renderNotesDocuments(data.documents || []);
        if (data.success) {
          if (statusEl) statusEl.textContent = `Uploaded ${file.name} ✓`;
        } else {
          allOk = false;
          if (statusEl) statusEl.textContent = data.message || `Failed to read ${file.name}`;
        }
      } catch (e) {
        allOk = false;
        if (statusEl) statusEl.textContent = `Failed to upload ${file.name}.`;
      }
    }
  } finally {
    if (uploadBtn) uploadBtn.disabled = false;
  }
  return allOk;
}

async function deleteNoteDoc(docId) {
  try {
    const res = await fetch('/api/notes/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: docId }),
    });
    const data = await res.json();
    renderNotesDocuments(data.documents || []);
  } catch (e) {}
}

async function clearAllNotes() {
  try {
    const res = await fetch('/api/notes/clear', { method: 'POST' });
    const data = await res.json();
    renderNotesDocuments(data.documents || []);
    const statusEl = document.getElementById('notesUploadStatus');
    if (statusEl) statusEl.textContent = 'Click to select PDF, Image, Word, Excel, Slides, or Text files';
  } catch (e) {}
}

/* ============================================================
   9. Feature 5: Top 5 Daily News
   ============================================================ */
let latestBriefingData = null;

function initBriefingUI() {
  const modal = document.getElementById('briefingModal');
  if (modal) {
    modal.addEventListener('click', (e) => {
      if (e.target === modal) closeBriefingModal();
    });
  }
}

function renderBriefingUI(data) {
  if (!data) return;
  const news = data.news || {};
  const items = news.items || [];
  const isOffline = Boolean(news.offline || news.cached || news.feed_name === 'Offline' || String(news.feed_name || '').includes('Offline'));

  const newsTitleEl = document.getElementById('briefingNewsFeedTitle');
  const newsListEl = document.getElementById('briefingNewsList');
  if (newsTitleEl) {
    if (isOffline && items.length > 0) {
      newsTitleEl.textContent = `Device Offline · Network Not Connected · Saved ${news.updated_at || 'Earlier'}`;
    } else if (isOffline) {
      newsTitleEl.textContent = `Device Offline · Network Not Connected · Updated ${news.updated_at || 'Now'}`;
    } else {
      newsTitleEl.textContent = news.feed_name
        ? `${news.feed_name} · Updated ${news.updated_at || 'Today'}`
        : 'Latest top headlines — click any story to read';
    }
  }
  if (newsListEl) {
    if (items.length > 0) {
      const offlineBanner = isOffline
        ? `<div class="briefing-offline-notice">${escapeHtml(news.error || 'Your device is offline — the network is not connected. Showing previously saved headlines below.')}</div>`
        : '';
      newsListEl.innerHTML = offlineBanner + items.map(item => `
        <a class="briefing-news-item" href="${escapeHtml(item.link || '#')}" target="_blank" rel="noopener noreferrer">
          <span class="news-rank-badge">${Number(item.rank)}</span>
          <span class="news-item-body">
            <span class="news-item-title">${escapeHtml(item.title)}</span>
            <span class="news-item-meta">${escapeHtml(item.source || 'News')} · ${escapeHtml(item.published || 'Today')}</span>
          </span>
        </a>
      `).join('');
    } else {
      const emptyMsg = news.error || (isOffline
        ? 'Your device is offline — the network is not connected. Connect to Wi-Fi and click Refresh to fetch the latest daily news.'
        : 'No headlines loaded yet.');
      newsListEl.innerHTML = `<div class="empty-state">${escapeHtml(emptyMsg)}</div>`;
    }
  }
}

function openBriefingModal() {
  const modal = document.getElementById('briefingModal');
  if (!modal) return;
  modal.style.display = 'flex';
  modal.setAttribute('aria-hidden', 'false');
  refreshDailyNews();
}

function closeBriefingModal() {
  const modal = document.getElementById('briefingModal');
  if (!modal) return;
  modal.style.display = 'none';
  modal.setAttribute('aria-hidden', 'true');
}

async function refreshDailyNews() {
  const titleEl = document.getElementById('briefingNewsFeedTitle');
  const listEl = document.getElementById('briefingNewsList');
  if (titleEl) titleEl.textContent = 'Checking network and fetching latest headlines...';
  if (listEl) listEl.innerHTML = '<div class="empty-state">Fetching latest daily top 5 headlines...</div>';
  try {
    const res = await fetch('/api/briefing/news', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh: true }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const news = await res.json();
    latestBriefingData = { news };
    renderBriefingUI(latestBriefingData);
  } catch (e) {
    const offlineMsg = 'Your device is offline — the network is not connected. Connect to Wi-Fi and click Refresh to fetch the latest daily news.';
    const fallback = {
      news: {
        offline: true,
        feed_name: 'Device Offline · Network Not Connected',
        updated_at: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        items: [],
        error: offlineMsg,
        spoken_summary: offlineMsg,
      },
    };
    latestBriefingData = fallback;
    renderBriefingUI(fallback);
  }
}

async function speakNewsOnly() {
  if (!latestBriefingData || !latestBriefingData.news || !(latestBriefingData.news.items || []).length) {
    await refreshDailyNews();
  }
  const msg = latestBriefingData?.news?.spoken_summary;
  if (msg) speakBrowser(msg, true);
}

/* ============================================================
   10. Interactive Screen Time App Breakdown Modal
   ============================================================ */
function initScreenTimeModal() {
  const modal = document.getElementById('screenTimeModal');
  if (modal) {
    modal.addEventListener('click', (e) => {
      if (e.target === modal) closeScreenTimeModal();
    });
  }
}

async function openScreenTimeModal() {
  const modal = document.getElementById('screenTimeModal');
  if (!modal) return;
  modal.style.display = 'flex';
  modal.setAttribute('aria-hidden', 'false');
  if (latestScreenTimeData) {
    renderScreenTimeModal(latestScreenTimeData);
  }
  await pollState();
  if (latestScreenTimeData) {
    renderScreenTimeModal(latestScreenTimeData);
  }
}

function closeScreenTimeModal() {
  const modal = document.getElementById('screenTimeModal');
  if (!modal) return;
  modal.style.display = 'none';
  modal.setAttribute('aria-hidden', 'true');
}

let lastScreenTimeModalSig = '';

function renderScreenTimeModal(st) {
  if (!st) return;
  const subEl = document.getElementById('stModalSubtitle');
  const activeEl = document.getElementById('stModalActive');
  const streakEl = document.getElementById('stModalStreak');
  const switchesEl = document.getElementById('stModalSwitches');
  const idleEl = document.getElementById('stModalIdle');
  const listEl = document.getElementById('stModalAppsList');

  const isIdle = st.status === 'idle';
  const apps = st.all_apps || st.top_apps || [];
  const modalSig = `${st.active_seconds}:${st.idle_seconds}:${st.switches}:${st.status}:${st.longest_streak_seconds}:${st.current_app}:${apps.length}`;
  if (modalSig === lastScreenTimeModalSig && listEl && listEl.children.length > 0) return;
  lastScreenTimeModalSig = modalSig;
  if (subEl) {
    subEl.textContent = isIdle
      ? 'Status: Paused (Idle / Away) · Live local foreground tracking'
      : `Current active window: ${st.current_app || 'Desktop'}`;
  }
  if (activeEl) activeEl.textContent = formatClockHMS(st.active_seconds);
  if (streakEl) streakEl.textContent = formatCompactDur(st.longest_streak_seconds);
  if (switchesEl) switchesEl.textContent = String(st.switches || 0);
  if (idleEl) idleEl.textContent = formatCompactDur(st.idle_seconds);

  if (listEl) {
    if (!apps.length) {
      listEl.innerHTML = '<div class="empty-state">No per-app screen time recorded yet today. Use apps normally to build your list.</div>';
      return;
    }
    listEl.innerHTML = apps.map((app, i) => {
      const isCurrent = !isIdle && st.current_app && app.name === st.current_app;
      const pct = Math.max(2, Math.min(100, Number(app.pct || 0)));
      return `
        <div class="st-modal-row">
          <div class="st-modal-row-top">
            <div class="st-modal-left">
              <span class="st-modal-rank">${i + 1}</span>
              <span class="st-modal-name">${escapeHtml(app.name)}</span>
              ${isCurrent ? '<span class="st-modal-current-pill">Current</span>' : ''}
            </div>
            <span class="st-modal-metrics">${formatDetailedAppDur(app.seconds)} · ${app.pct}%</span>
          </div>
          <div class="st-modal-bar-bg">
            <div class="st-modal-bar-fill st-color-${i % 4}" style="width:${pct}%"></div>
          </div>
        </div>
      `;
    }).join('');
  }
}

function speakScreenTimeReport() {
  const st = latestScreenTimeData;
  if (!st) return;
  const apps = (st.all_apps || st.top_apps || []).slice(0, 5);
  const activeDur = formatCompactDur(st.active_seconds);
  if (!apps.length) {
    speakBrowser(`Today's active screen time is ${activeDur}. No per-app usage has accumulated yet.`, true);
    return;
  }
  const summary = apps.map(a => `${a.name} for ${formatCompactDur(a.seconds)} (${a.pct} percent)`).join(', ');
  speakBrowser(`Your active screen time is ${activeDur} across ${st.switches || 0} switches. Top apps: ${summary}.`, true);
}


