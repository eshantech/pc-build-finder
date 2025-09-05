// ===== Fast Job Title autocomplete via /api/titles =====
const jobInput = document.getElementById('job_search');
if (jobInput) {
  const aw = new Awesomplete(jobInput, { minChars: 1, maxItems: 30, autoFirst: true });

  jobInput.addEventListener('input', async function () {
    const q = this.value.trim();
    try {
      const r = await fetch(`/api/titles?q=${encodeURIComponent(q)}&limit=30`);
      aw.list = await r.json();
    } catch {
      aw.list = [];
    }
  });

  jobInput.addEventListener('awesomplete-selectcomplete', function () {
    document.getElementById('text').value = this.value || '';
  });
}

// ===== AI helper (with choice buttons) =====
let _aiSuggestion = "";
let _aiMatched = "";

document.getElementById('ai_btn')?.addEventListener('click', async function () {
  const about = document.getElementById('about').value || '';
  const out = document.getElementById('ai_out');
  const choice = document.getElementById('ai_choice');

  out.textContent = 'Thinking...';
  choice.classList.add('d-none');
  _aiSuggestion = "";
  _aiMatched = "";

  try {
    const r = await fetch('/ai_suggest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: about })
    });
    const j = await r.json();

    _aiSuggestion = (j.suggestion || '').trim();
    _aiMatched = (j.matched || '').trim();

    const aiLine = _aiSuggestion ? `<b>${_aiSuggestion}</b>` : '<i>—</i>';
    const dsLine = _aiMatched ? `<b>${_aiMatched}</b>` : '<span class="text-warning">No close dataset match</span>';

    out.innerHTML = `AI suggestion: ${aiLine}<br>Matched dataset title: ${dsLine}`;
    document.getElementById('use_ai').disabled = !_aiSuggestion;
    document.getElementById('use_match').disabled = !_aiMatched;
    choice.classList.remove('d-none');
  } catch (e) {
    out.textContent = 'AI helper unavailable. Please type your title/purpose.';
    choice.classList.add('d-none');
  }
});

document.getElementById('use_ai')?.addEventListener('click', function () {
  const v = _aiSuggestion || '';
  document.getElementById('text').value = v;
  if (jobInput) jobInput.value = v;
});

document.getElementById('use_match')?.addEventListener('click', function () {
  const v = _aiMatched || '';
  document.getElementById('text').value = v;
  if (jobInput) jobInput.value = v;
});

// ===== USD↔LKR utilities =====
const rateInput = document.getElementById('rate_lkr');

function getRate() {
  const r = parseFloat(rateInput?.value);
  return (isFinite(r) && r > 0) ? r : 350;
}

// Update all displayed Rs values at chosen rate
function updateAllLKR() {
  const r = getRate();
  document.querySelectorAll('[data-usd]').forEach(el => {
    const usd = parseFloat(el.getAttribute('data-usd'));
    const lkr = usd * r;
    const span = el.querySelector('.lkr');
    if (span) span.textContent = 'Rs ' + lkr.toLocaleString(undefined, { maximumFractionDigits: 2 });
  });
  document.querySelectorAll('#rateEcho').forEach(el => el.textContent = r.toFixed(2));
}

rateInput?.addEventListener('input', updateAllLKR);
updateAllLKR();

// ===== Local (LKR) → USD conversion for budget fields =====
const minUSD = document.getElementById('budget_min_usd');
const maxUSD = document.getElementById('budget_max_usd');
const minLKR = document.getElementById('budget_min_lkr');
const maxLKR = document.getElementById('budget_max_lkr');
const btnConvert = document.getElementById('convert_local_to_usd');

btnConvert?.addEventListener('click', () => {
  const r = getRate();
  const lmin = parseFloat(minLKR.value);
  const lmax = parseFloat(maxLKR.value);

  if ((!isFinite(lmin) && !isFinite(lmax)) || (lmin <= 0 && lmax <= 0)) {
    alert('Enter at least one valid local (LKR) value.');
    return;
  }

  let usdMin = isFinite(lmin) && lmin > 0 ? lmin / r : 0;
  let usdMax = isFinite(lmax) && lmax > 0 ? lmax / r : 0;

  // Mirror one bound if only one entered
  if (usdMin && !usdMax) usdMax = usdMin;
  if (!usdMin && usdMax) usdMin = usdMax;

  // Ensure correct order
  if (usdMin > usdMax) [usdMin, usdMax] = [usdMax, usdMin];

  minUSD.value = Math.round(usdMin);
  maxUSD.value = Math.round(usdMax);

  // UX ping
  minUSD.classList.add('is-valid');
  maxUSD.classList.add('is-valid');
  setTimeout(() => {
    minUSD.classList.remove('is-valid');
    maxUSD.classList.remove('is-valid');
  }, 800);
});
// Smooth auto height for <details.ai-helper>
const aiDetails = document.querySelector('details.ai-helper');
if (aiDetails) {
  const panel = aiDetails.querySelector('.ai-panel');

  aiDetails.addEventListener('toggle', () => {
    if (aiDetails.open) {
      // expand: set to content height, then to a big value after transition completes
      panel.style.maxHeight = panel.scrollHeight + 'px';
      panel.addEventListener('transitionend', function t(e) {
        if (e.propertyName === 'max-height') {
          panel.style.maxHeight = '999px';
          panel.removeEventListener('transitionend', t);
        }
      });
    } else {
      // collapse: start from current height back to 0
      panel.style.maxHeight = panel.scrollHeight + 'px';
      requestAnimationFrame(() => { panel.style.maxHeight = '0px'; });
    }
  });
}
// ===== No-build / out-of-range popup helper =====
function showNoBuildPopup(message) {
  const popup = document.getElementById('noBuildPopup');
  const msg   = document.getElementById('popupMessage');
  if (!popup) return;
  if (msg && message) msg.innerHTML = message;

  popup.style.display = 'block';
  // ensure animation can replay if popup was shown before
  popup.style.animation = 'none';
  // force reflow
  void popup.offsetWidth;
  popup.style.animation = 'popIn 0.5s ease-out';

  // optional auto-hide after 5s
  setTimeout(() => {
    if (popup.style.display === 'block') popup.style.display = 'none';
  }, 5000);
}

// Auto-trigger popup if template sets a flag.
// Supported ways to pass the flag (use any ONE of these in index.html):
//  1) window.SHOW_POPUP = true;
//  2) <body data-show-popup="true">
//  3) <input type="hidden" id="show_popup_flag" value="true">
document.addEventListener('DOMContentLoaded', () => {
  let shouldShow = false;

  // 1) global var
  if (typeof window.SHOW_POPUP !== 'undefined') {
    shouldShow = !!window.SHOW_POPUP;
  }

  // 2) body data attribute
  if (!shouldShow && document.body) {
    const attr = document.body.getAttribute('data-show-popup');
    if (attr) shouldShow = (attr === 'true' || attr === '1');
  }

  // 3) hidden input
  if (!shouldShow) {
    const flagEl = document.getElementById('show_popup_flag');
    if (flagEl) {
      const v = (flagEl.value || '').toLowerCase();
      shouldShow = (v === 'true' || v === '1' || v === 'yes');
    }
  }

  if (shouldShow) {
    showNoBuildPopup('This build isn’t within your price range. Please use the <a href="/customize">Customize</a> section.');
  }
});
// ---------- Customize page helpers ----------
function getSelectedLabel(key) {
  const sel = document.querySelector(`select[name="${key}"]`);
  if (!sel) return "";
  const opt = sel.options[sel.selectedIndex];
  return (opt && opt.text) ? opt.text.trim() : "";
}
function extractNameOnly(label) {
  const idx = label.indexOf(" — ");
  return (idx >= 0 ? label.slice(0, idx) : label).trim();
}

// ---------- Popup show/hide ----------
const EDU_BACKDROP = document.getElementById("eduBackdrop");
const EDU_MODAL    = document.getElementById("eduModal");
const EDU_NAME     = document.getElementById("eduName");
const EDU_TEXT     = document.getElementById("eduText");
const EDU_CLOSE    = document.querySelector("#eduModal .edu-close");

function showEdu(name, text) {
  if (!EDU_MODAL || !EDU_BACKDROP) return;
  EDU_NAME.textContent = name || "";
  EDU_TEXT.textContent = text || "";
  EDU_BACKDROP.style.display = "block";
  EDU_MODAL.style.display = "block";
  // restart animation
  EDU_MODAL.style.animation = "none"; void EDU_MODAL.offsetWidth;
  EDU_MODAL.style.animation = "eduPop .35s ease forwards";
}
function hideEdu() {
  if (!EDU_MODAL || !EDU_BACKDROP) return;
  EDU_MODAL.style.display = "none";
  EDU_BACKDROP.style.display = "none";
}
EDU_CLOSE?.addEventListener("click", hideEdu);
EDU_BACKDROP?.addEventListener("click", hideEdu);

// ---------- Copy toast ----------
const COPY_TOAST = document.getElementById("copyToast");
function showToast(msg) {
  if (!COPY_TOAST) return;
  COPY_TOAST.textContent = msg || "Copied!";
  COPY_TOAST.style.display = "block";
  setTimeout(() => { COPY_TOAST.style.display = "none"; }, 1200);
}

// ---------- Explain buttons (Gemini-backed) ----------
document.querySelectorAll(".explain-btn").forEach(btn => {
  btn.addEventListener("click", async () => {
    const key   = btn.getAttribute("data-key");
    const label = getSelectedLabel(key);
    const name  = extractNameOnly(label);
    if (!name) return;

    showEdu(name, "Thinking…");

    try {
      const r = await fetch("/ai/explain_component", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key, name })
      });
      const j = await r.json();
      if (j && j.ok) {
        showEdu(name, j.explanation || "No explanation available.");
      } else {
        showEdu(name, "AI helper unavailable. Please try again later.");
      }
    } catch {
      showEdu(name, "AI helper unavailable. Please try again later.");
    }
  });
});

// ---------- Copy name buttons ----------
document.querySelectorAll(".copy-btn").forEach(btn => {
  btn.addEventListener("click", async () => {
    const key   = btn.getAttribute("data-key");
    const label = getSelectedLabel(key);
    const name  = extractNameOnly(label);
    if (!name) return;
    try {
      await navigator.clipboard.writeText(name);
      showToast("Copied: " + name);
    } catch {
      showToast("Copied!");
    }
  });
});
 // --- NEW: Translate compatibility output to Sinhala ---
  document.getElementById('compatSinhala')?.addEventListener('click', async () => {
    const src = (document.getElementById('compatOut').textContent || '').trim();
    const outSi = document.getElementById('compatOutSi');
    if (!src) { outSi.textContent = 'No analysis to translate yet.'; return; }
    outSi.textContent = 'Translating…';
    try {
      const r = await fetch('/ai/translate', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({ text: src, target: 'si' })
      });
      const j = await r.json();
      outSi.textContent = (j && j.ok) ? j.translated : 'Translation unavailable.';
    } catch {
      outSi.textContent = 'Translation unavailable.';
    }
  });

  // --- NEW: Translate last assistant reply in the chat to Sinhala ---
  document.getElementById('chatTranslate')?.addEventListener('click', async () => {
    // look for the last assistant message in our msgs array
    let lastAssistant = null;
    for (let i = msgs.length - 1; i >= 0; i--) {
      if (msgs[i].role === 'assistant') { lastAssistant = msgs[i].content; break; }
    }
    if (!lastAssistant) { addMessage('assistant', 'There is no assistant reply to translate yet.'); return; }
    try {
      const r = await fetch('/ai/translate', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({ text: lastAssistant, target: 'si' })
      });
      const j = await r.json();
      const si = (j && j.ok) ? j.translated : 'Translation unavailable.';
      // show as a new assistant message with a flag prefix
      addMessage('assistant', '🇱🇰 ' + si);
    } catch {
      addMessage('assistant', 'Translation unavailable.');
    }
  });
  // --- Validation FX helpers ---
window.markInvalid = function(selectorList=[]) {
  selectorList.forEach(sel => {
    document.querySelectorAll(sel).forEach(inp => inp.classList.add('input-error'));
  });
  // shake the form card
  const box = document.querySelector('.card-glow') || document.querySelector('form');
  if (box) {
    box.classList.remove('shake-x'); // reset if already shaking
    void box.offsetWidth;            // trick: restart animation
    box.classList.add('shake-x');
  }
};

window.markSuccess = function(selectorList=[]) {
  selectorList.forEach(sel => {
    document.querySelectorAll(sel).forEach(inp => inp.classList.add('input-success'));
  });
};
// --- Validation FX helpers (error glow + shake) ---
window.markInvalid = function(selectorList=[]) {
  selectorList.forEach(sel => {
    document.querySelectorAll(sel).forEach(inp => inp.classList.add('input-error'));
  });
  const box = document.querySelector('.card-glow') || document.querySelector('form');
  if (box) {
    box.classList.remove('shake-x');
    void box.offsetWidth;
    box.classList.add('shake-x');
  }
};
window.markSuccess = function(selectorList=[]) {
  selectorList.forEach(sel => {
    document.querySelectorAll(sel).forEach(inp => inp.classList.add('input-success'));
  });
};

// --- Tiny toast helper (success/error banners) ---
(function(){
  const rootId = 'toast-root';
  function ensureRoot(){
    let r = document.getElementById(rootId);
    if(!r){ r = document.createElement('div'); r.id = rootId; document.body.appendChild(r); }
    return r;
  }
  window.showToast = function(msg, ms=1800){
    const r = ensureRoot();
    const div = document.createElement('div');
    div.className = 'toast-bubble';
    div.textContent = msg || 'Done';
    r.appendChild(div);
    setTimeout(()=> div.remove(), ms);
  };
  window.showSuccess = (msg)=> window.showToast('✅ ' + (msg||'Success'));
  window.showError   = (msg)=> window.showToast('⚠️ ' + (msg||'Error'));
})();
// ===== LOGIN FORM VALIDATION =====
const loginForm = document.getElementById('loginForm');
if (loginForm) {
  loginForm.addEventListener('submit', (e) => {
    const id = document.getElementById('l_id').value.trim();
    const pw = document.getElementById('l_pwd').value;
    const bad = [];
    if (!id) bad.push('#l_id');
    if (!pw) bad.push('#l_pwd');
    if (bad.length) {
      e.preventDefault();
      if (window.markInvalid) window.markInvalid(bad);
      if (window.showError) window.showError('Please enter your credentials');
    }
  });
}

// ===== SUCCESS POPUP COUNTDOWN =====
const cdSpan = document.getElementById('cd');
if (cdSpan) {
  let n = parseInt(cdSpan.textContent, 10) || 3;
  const t = setInterval(() => {
    n -= 1;
    cdSpan.textContent = n;
    if (n <= 0) {
      clearInterval(t);
      window.location.href = "/";
    }
  }, 1000);
}

// global helpers so templates can call the modal
window.__showEdu = function(name, text){ if (typeof showEdu === 'function') showEdu(name, text); };
window.__hideEdu = function(){ if (typeof hideEdu === 'function') hideEdu(); };
