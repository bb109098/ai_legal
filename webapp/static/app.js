(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var HDR = { 'X-AI-Legal-UI': '1' };
  var state = { files: [], jobId: null, timer: null, health: {}, sroTimer: null, sroItems: [], sroIdx: -1, view: null };

  function api(path, opts) {
    opts = opts || {};
    opts.headers = Object.assign({}, HDR, opts.headers || {});
    return fetch(path, opts).then(function (r) {
      if (r.ok) return r.headers.get('content-type') && r.headers.get('content-type').indexOf('json') >= 0 ? r.json() : r.text();
      return r.json().catch(function () { return {}; }).then(function (b) {
        var e = new Error(b.detail || ('Request failed (' + r.status + ')'));
        e.status = r.status; throw e;
      });
    });
  }

  function show(name) {
    ['viewNew', 'viewProgress', 'viewFailed', 'viewResult'].forEach(function (v) { $(v).hidden = (v !== name); });
    if (state.view !== name) {
      state.view = name;
      window.scrollTo(0, 0);
    }
  }
  function toast(msg) {
    var t = $('toast'); t.textContent = msg; t.hidden = false;
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.hidden = true; }, 3500);
  }
  function stopPolling() { if (state.timer) { clearTimeout(state.timer); state.timer = null; } }
  function titleOf(j) { return 'Document ' + j.doc + '/' + j.year; }

  // ---------- new case form ----------
  function setFormError(msg) { var e = $('formError'); e.textContent = msg || ''; e.hidden = !msg; }

  function fmtSize(n) { return n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'; }
  function renderFiles() {
    var ul = $('fileList'); ul.innerHTML = '';
    state.files.forEach(function (f, i) {
      var li = document.createElement('li');
      var s = document.createElement('span'); s.textContent = f.name + '  (' + fmtSize(f.size) + ')';
      var b = document.createElement('button'); b.type = 'button'; b.className = 'rm'; b.setAttribute('aria-label', 'Remove ' + f.name); b.textContent = '\u00d7';
      b.onclick = function () { state.files.splice(i, 1); renderFiles(); };
      li.appendChild(s); li.appendChild(b); ul.appendChild(li);
    });
  }
  function addFiles(list) {
    var ok = /\.(pdf|jpe?g|png|tiff?)$/i;
    Array.prototype.forEach.call(list, function (f) {
      if (!ok.test(f.name)) { toast(f.name + ' is not a PDF, JPG, PNG or TIFF file.'); return; }
      if (f.size > 25 * 1024 * 1024) { toast(f.name + ' is larger than 25 MB.'); return; }
      if (state.files.length >= 10) { toast('At most 10 files.'); return; }
      state.files.push(f);
    });
    renderFiles();
  }

  function initDrop() {
    var drop = $('drop'), input = $('files');
    drop.onclick = function () { input.click(); };
    drop.onkeydown = function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } };
    input.onchange = function () { addFiles(input.files); input.value = ''; };
    ['dragenter', 'dragover'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('over'); }); });
    ['dragleave', 'drop'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('over'); }); });
    drop.addEventListener('drop', function (e) { addFiles(e.dataTransfer.files); });
  }

  // ---------- SRO combobox ----------
  function closeSro() { $('sroList').hidden = true; $('sroInput').setAttribute('aria-expanded', 'false'); state.sroIdx = -1; }
  function pickSro(item) {
    $('sroInput').value = item.label; $('sro').value = item.sro_id || item.name; closeSro();
  }
  function renderSro(items) {
    var ul = $('sroList'); ul.innerHTML = ''; state.sroItems = items; state.sroIdx = -1;
    if (!items.length) { closeSro(); return; }
    items.forEach(function (it, i) {
      var li = document.createElement('li'); li.setAttribute('role', 'option');
      li.textContent = it.name;
      if (it.district) { var s = document.createElement('small'); s.textContent = it.district; li.appendChild(s); }
      li.onmousedown = function (e) { e.preventDefault(); pickSro(it); };
      ul.appendChild(li);
    });
    ul.hidden = false; $('sroInput').setAttribute('aria-expanded', 'true');
  }
  function markSro() {
    Array.prototype.forEach.call($('sroList').children, function (li, i) { li.setAttribute('aria-selected', i === state.sroIdx ? 'true' : 'false'); if (i === state.sroIdx) li.scrollIntoView({ block: 'nearest' }); });
  }
  function initSro() {
    var inp = $('sroInput');
    inp.addEventListener('input', function () {
      $('sro').value = '';
      clearTimeout(state.sroTimer);
      state.sroTimer = setTimeout(function () {
        api('/api/sros?q=' + encodeURIComponent(inp.value.trim()) + '&limit=12').then(renderSro).catch(function () {});
      }, 150);
    });
    inp.addEventListener('focus', function () { api('/api/sros?q=' + encodeURIComponent(inp.value.trim()) + '&limit=12').then(renderSro).catch(function () {}); });
    inp.addEventListener('blur', function () { setTimeout(closeSro, 120); });
    inp.addEventListener('keydown', function (e) {
      var n = state.sroItems.length;
      if (e.key === 'ArrowDown' && n) { e.preventDefault(); state.sroIdx = (state.sroIdx + 1) % n; markSro(); }
      else if (e.key === 'ArrowUp' && n) { e.preventDefault(); state.sroIdx = (state.sroIdx - 1 + n) % n; markSro(); }
      else if (e.key === 'Enter' && state.sroIdx >= 0) { e.preventDefault(); pickSro(state.sroItems[state.sroIdx]); }
      else if (e.key === 'Escape') { closeSro(); }
    });
  }

  function submitNew(e) {
    e.preventDefault(); setFormError('');
    var doc = $('doc').value.trim(), year = $('year').value.trim(), sro = $('sro').value || $('sroInput').value.trim();
    if (!/^\d{1,7}$/.test(doc)) return setFormError('Enter the document number using digits only.');
    if (!/^(19|20)\d{2}$/.test(year)) return setFormError('Enter a 4-digit registration year, for example 2021.');
    if (!sro) return setFormError('Choose the Sub-Registrar office from the list.');
    if (!$('confirmLive').checked) return setFormError('Please tick the box to confirm you understand this contacts the government portal.');
    var fd = new FormData();
    fd.append('mode', 'live'); fd.append('doc', doc); fd.append('year', year); fd.append('sro', sro);
    fd.append('confirm_live', '1');
    state.files.forEach(function (f) { fd.append('files', f, f.name); });
    $('startBtn').disabled = true;
    api('/api/jobs', { method: 'POST', body: fd }).then(function (j) { openJob(j.id); })
      .catch(function (err) { setFormError(err.message); })
      .then(function () { $('startBtn').disabled = false; });
  }

  function openSaved() {
    var name = $('savedSelect').value; if (!name) return;
    var fd = new FormData(); fd.append('mode', 'saved'); fd.append('saved_run', name);
    $('savedBtn').disabled = true;
    api('/api/jobs', { method: 'POST', body: fd }).then(function (j) { openJob(j.id); })
      .catch(function (err) { toast(err.message); })
      .then(function () { $('savedBtn').disabled = false; });
  }

  // ---------- recent list ----------
  var CHIP = { done: 'Ready', running: 'In progress', queued: 'Queued', waiting_captcha: 'Needs code', waiting_confirm: 'Needs your check', failed: 'Failed', cancelled: 'Cancelled', stopped: 'Stopped' };
  function loadRecent() {
    api('/api/jobs').then(function (jobs) {
      var ul = $('recent'); ul.innerHTML = '';
      $('recentCard').hidden = !jobs.length;
      jobs.forEach(function (j) {
        var li = document.createElement('li'); li.tabIndex = 0;
        var left = document.createElement('div');
        var t = document.createElement('div'); t.className = 't'; t.textContent = titleOf(j);
        var s = document.createElement('div'); s.className = 's'; s.textContent = (j.sro_name || '') + (j.kind === 'saved' ? '  (saved case)' : '');
        left.appendChild(t); left.appendChild(s);
        var c = document.createElement('span'); c.className = 'chip ' + j.status; c.textContent = CHIP[j.status] || j.status;
        li.appendChild(left); li.appendChild(c);
        li.onclick = function () { openJob(j.id); };
        li.onkeydown = function (e) { if (e.key === 'Enter') openJob(j.id); };
        ul.appendChild(li);
      });
    }).catch(function () {});
  }

  // ---------- job views ----------
  function openJob(id) { location.hash = '#/job/' + id; }
  function goNew() { stopPolling(); state.jobId = null; location.hash = '#/'; }

  function renderStepper(j) {
    var ol = $('stepper'); ol.innerHTML = '';
    j.stages.forEach(function (label, i) {
      var li = document.createElement('li');
      var dot = document.createElement('span'); dot.className = 'dot';
      var cls = i < j.stage_index ? 'done' : (i === j.stage_index ? 'active' : '');
      if (cls === 'done') dot.textContent = '\u2713';
      if (cls === 'active' && (j.status === 'waiting_captcha' || j.status === 'waiting_confirm')) cls = 'active wait';
      li.className = cls; li.appendChild(dot);
      var s = document.createElement('span'); s.textContent = label; li.appendChild(s);
      ol.appendChild(li);
    });
  }

  // The image is loaded once per portal request (identified by id) and the typed text is never
  // cleared while the same image is on screen.
  var cap = { id: null, shown: false, answered: null, ignoreUntil: 0 };
  function hideCaptcha() {
    $('captchaCard').hidden = true; cap.shown = false; cap.id = null; $('captchaImg').removeAttribute('src');
  }
  function setText(id, text) { var e = $(id); e.textContent = text || ''; e.hidden = !text; }

  // ---------- customer step views ----------
  var NOT_FOUND = 'Not found on the deed';
  function el(tag, cls, text) {
    var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e;
  }
  function fact(dl, label, value) {
    dl.appendChild(el('dt', null, label));
    var dd = el('dd', value ? null : 'missing', value || NOT_FOUND); dl.appendChild(dd);
  }
  function listOrNull(a) { return a && a.length ? a.join(', ') : ''; }

  function renderConfirm(j) {
    var card = (j.progress && j.progress.card) || null;
    var on = j.status === 'waiting_confirm' && card && j.confirm_id !== conf.answered;
    $('confirmCard').hidden = !on;
    if (!on) return;
    if (conf.id === j.confirm_id) return;
    conf.id = j.confirm_id;
    var dl = $('confirmFacts'); dl.innerHTML = '';
    fact(dl, 'Present title holder', listOrNull(card.title_holders));
    fact(dl, 'Seller', listOrNull(card.sellers));
    fact(dl, 'Deed', [card.deed_type, card.deed_date].filter(Boolean).join(' on '));
    fact(dl, 'Document', [card.document, card.office].filter(Boolean).join(', '));
    var box = $('confirmProps'); box.innerHTML = '';
    (card.properties || []).forEach(function (p, i) {
      var wrap = el('div', 'prop');
      if (card.properties.length > 1) wrap.appendChild(el('h3', null, 'Property ' + (i + 1)));
      var pd = el('dl', 'facts');
      fact(pd, 'Village', p.village); fact(pd, 'Taluk', p.taluk); fact(pd, 'District', p.district);
      fact(pd, 'Survey number', p.survey_no); fact(pd, 'Plot number', p.plot_no); fact(pd, 'Extent', p.extent);
      if (p.flat_no) fact(pd, 'Flat', p.flat_no);
      if (p.door_no) fact(pd, 'Door number', p.door_no);
      if (p.street) fact(pd, 'Street', p.street);
      wrap.appendChild(pd); box.appendChild(wrap);
    });
    if (!(card.properties || []).length) box.appendChild(el('p', 'muted', 'No property details could be read from this deed.'));
    $('confirmError').hidden = true;
    $('confirmCaptcha').hidden = !j.confirm_captcha;
    $('confirmCaptchaCode').value = '';
    if (j.confirm_captcha) $('confirmCaptchaImg').src = '/api/jobs/' + state.jobId + '/confirm-captcha?t=' + Date.now();
    else $('confirmCaptchaImg').removeAttribute('src');
  }
  var conf = { id: null, answered: null };

  function chainLine(c) {
    var head = c.status === 'reading' ? 'Reading earlier deed ' + c.doc_id + '\u2026'
      : c.status === 'not_found' ? 'Earlier deed ' + c.doc_id + ' could not be read automatically'
      : 'Deed ' + c.doc_id;
    var bits = [];
    if (c.status === 'read') {
      if (c.deed_type) bits.push(c.deed_type);
      if (c.date) bits.push(c.date);
    }
    return { head: head, meta: bits.join(' \u00b7 '),
      who: c.status === 'read' && (c.sellers || c.buyers) ? ((listOrNull(c.sellers) || '?') + ' \u2192 ' + (listOrNull(c.buyers) || '?')) : '' };
  }
  function renderChain(list, target) {
    target.innerHTML = '';
    list.forEach(function (c) {
      var info = chainLine(c);
      var li = el('li', 'tl ' + c.status);
      li.appendChild(el('div', 'tl-head', info.head));
      if (info.meta) li.appendChild(el('div', 'tl-meta', info.meta));
      if (info.who) li.appendChild(el('div', 'tl-who', info.who));
      target.appendChild(li);
    });
  }

  var PERIOD_LABEL = { waiting: 'Waiting', fetching: 'Fetching', done: 'Done', none: 'No records', failed: 'Needs attention', code: 'Needs security code' };
  function yearOf(d) { var m = /(\d{4})$/.exec(d || ''); return m ? m[1] : d; }
  function renderPeriods(j) {
    var periods = (j.progress && j.progress.periods) || [];
    $('periodsCard').hidden = !periods.length;
    var ul = $('periodsList'); ul.innerHTML = '';
    var item = (j.captcha && j.captcha.item) || '';
    periods.forEach(function (p) {
      var status = p.status;
      if (j.status === 'waiting_captcha' && item && item.indexOf(p.date_start + ' to ' + p.date_end) >= 0) status = 'code';
      var li = el('li', 'period ' + status);
      li.appendChild(el('span', 'p-range', p.date_start + ' to ' + p.date_end));
      li.appendChild(el('span', 'p-count', status === 'none' ? '0 records' : (p.count + (p.count === 1 ? ' record' : ' records'))));
      li.appendChild(el('span', 'p-chip', PERIOD_LABEL[status] || status));
      ul.appendChild(li);
    });
  }

  function renderCaptchaContext(j) {
    var c = j.captcha || {}, pr = j.progress || {};
    setText('captchaPurpose', c.purpose);
    setText('captchaItem', c.item);
    var g = $('captchaGathered'); g.innerHTML = '';
    var holders = pr.card && pr.card.title_holders;
    var read = (pr.chain || []).filter(function (x) { return x.status === 'read'; });
    if (holders && holders.length) g.appendChild(el('p', null, 'Present title holder: ' + holders.join(', ')));
    if (read.length) {
      g.appendChild(el('p', 'muted small', 'Ownership read so far'));
      var ol = el('ol', 'timeline compact'); renderChain(read, ol); g.appendChild(ol);
    }
    g.hidden = !g.childNodes.length;
  }

  function renderProgress(j) {
    var pr = j.progress || {};
    var chain = pr.chain || [];
    $('chainCard').hidden = !chain.length;
    renderChain(chain, $('chainList'));
    renderPeriods(j);
    renderConfirm(j);
  }

  function answerConfirm(answer) {
    var fd = new FormData(); fd.append('answer', answer); fd.append('confirm_id', conf.id || '');
    if (answer === 'yes' && !$('confirmCaptcha').hidden) fd.append('code', $('confirmCaptchaCode').value);
    $('confirmError').hidden = true;
    api('/api/jobs/' + state.jobId + '/confirm', { method: 'POST', body: fd })
      .then(function () { conf.answered = conf.id; $('confirmCard').hidden = true; })
      .catch(function (err) { $('confirmError').textContent = err.message; $('confirmError').hidden = false; });
  }

  function showCaptcha(on, id) {
    if (!on || Date.now() < cap.ignoreUntil || (id && id === cap.answered)) { hideCaptcha(); return; }
    $('captchaCard').hidden = false;
    var isNew = id ? id !== cap.id : !cap.shown;
    if (isNew) {
      cap.id = id || 'unknown'; cap.shown = true;
      $('captchaImg').src = '/api/jobs/' + state.jobId + '/captcha?t=' + Date.now();
      $('captchaCode').value = ''; $('captchaCode').focus();
    }
  }

  function loadDevLog(boxId, preId) {
    if (!state.health.dev) return;
    $(boxId).hidden = false;
    api('/api/jobs/' + state.jobId + '/log').then(function (t) {
      var p = $(preId);
      var atBottom = !p.textContent || (p.scrollHeight - p.scrollTop - p.clientHeight) < 40;
      if (p.textContent !== t) {
        p.textContent = t;
        if (atBottom) p.scrollTop = p.scrollHeight;
      }
    }).catch(function () {});
  }

  function poll() {
    if (!state.jobId) return;
    var id = state.jobId;
    api('/api/jobs/' + id).then(function (j) {
      if (id !== state.jobId) return;
      if (j.status === 'done') return showResult(j);
      if (j.status === 'failed' || j.status === 'cancelled' || j.status === 'stopped') return showFailed(j);
      show('viewProgress');
      $('pTitle').textContent = titleOf(j); $('pSub').textContent = j.sro_name || '';
      renderStepper(j);
      var live = (j.progress && j.progress.step_message) || j.message || '';
      $('pMessage').textContent = j.status === 'waiting_captcha' ? 'Waiting for the security code.'
        : j.status === 'waiting_confirm' ? 'Please check the property details below.' : live;
      renderProgress(j);
      renderCaptchaContext(j);
      showCaptcha(j.status === 'waiting_captcha', j.captcha_id || '');
      loadDevLog('devLogBox', 'devLog');
      state.timer = setTimeout(poll, 1500);
    }).catch(function (err) {
      if (err.status === 404) { toast('That case no longer exists.'); return goNew(); }
      state.timer = setTimeout(poll, 3000);
    });
  }

  function showFailed(j) {
    stopPolling(); show('viewFailed');
    $('failTitle').textContent = j.status === 'stopped' ? 'This case was stopped'
      : j.status === 'cancelled' ? 'This case was cancelled' : 'We could not finish this report';
    $('failMsg').textContent = j.status === 'cancelled' ? 'This case was cancelled.' : (j.error || 'Something went wrong.');
    $('failMsg').className = j.status === 'stopped' ? 'banner info' : 'error-block';
    loadDevLog('devLogBox2', 'devLog2');
  }

  function syncLlmButtons(j) {
    var packReady = !!j.llm_pack_ready;
    var reportReady = !!j.llm_report_ready;
    var advPack = !!j.advocate_pack_ready;
    var advReady = !!j.advocate_report_ready;
    $('llmNote').hidden = false;
    $('btnAdvocatePack').hidden = false;
    $('btnAdvocatePack').textContent = advPack ? 'Refresh advocate opinion pack' : 'Prepare advocate opinion pack';
    $('dlAdvocatePack').hidden = !advPack;
    $('dlAdvocatePack').href = advPack ? ('/api/jobs/' + j.id + '/advocate-pack/download') : '#';
    $('dlAdvocate').hidden = !advReady;
    $('dlAdvocate').href = advReady ? ('/api/jobs/' + j.id + '/advocate-report/download') : '#';
    $('btnLlmPack').hidden = false;
    $('btnLlmPack').textContent = packReady ? 'Refresh LLM review pack' : 'Prepare LLM review pack';
    $('dlLlmPack').hidden = !packReady;
    $('dlLlmPack').href = packReady ? ('/api/jobs/' + j.id + '/llm-pack/download') : '#';
    $('btnLlmReport').hidden = false;
    $('dlLlmReport').hidden = !reportReady;
    $('dlLlmReport').href = reportReady ? ('/api/jobs/' + j.id + '/llm-report/download') : '#';
  }

  function showResult(j) {
    stopPolling(); show('viewResult');
    var base = '/api/jobs/' + j.id + '/report';
    $('rTitle').textContent = titleOf(j); $('rSub').textContent = j.sro_name || '';
    $('reportFrame').src = base + '?t=' + Date.now();
    $('dlHtml').href = base + '/download';
    $('dlPdf').href = base + '/pdf'; $('dlPdf').classList.toggle('disabled', !state.health.pdf);
    $('incompleteNote').hidden = j.bundle_complete !== false;
    syncLlmButtons(j);
    var ups = j.uploads || [], used = ups.filter(function (u) { return u.used_in_report; }).length;
    $('uploadNote').hidden = !ups.length;
    $('uploadNote').textContent = used
      ? used + ' of your uploaded files were read as land records (patta, chitta, A-Register or town survey extract) and checked against the property. The rest were kept with this case but were not used.'
      : 'Your uploaded files were kept with this case but were not used in this report.';
  }

  function route() {
    stopPolling();
    var m = /^#\/job\/(\d{8}_\d{6}_[0-9a-f]{6})$/.exec(location.hash);
    if (m) { state.jobId = m[1]; show('viewProgress'); poll(); return; }
    state.jobId = null; show('viewNew'); loadRecent();
    api('/api/budget').then(function (b) { $('budget').textContent = b.line || ''; }).catch(function () {});
  }

  // ---------- wiring ----------
  function init() {
    initDrop(); initSro();
    $('newForm').addEventListener('submit', submitNew);
    $('savedBtn').onclick = openSaved;
    $('failNew').onclick = goNew; $('newBtn').onclick = goNew;
    $('cancelBtn').onclick = function () {
      api('/api/jobs/' + state.jobId + '/cancel', { method: 'POST' }).then(function () { poll(); }).catch(function (e) { toast(e.message); });
    };
    $('confirmYes').onclick = function () { answerConfirm('yes'); };
    $('confirmNo').onclick = function () { answerConfirm('no'); };
    $('captchaForm').addEventListener('submit', function (e) {
      e.preventDefault();
      var sentId = cap.id && cap.id !== 'unknown' ? cap.id : '';
      var fd = new FormData(); fd.append('code', $('captchaCode').value); fd.append('captcha_id', sentId);
      $('captchaError').hidden = true;
      api('/api/jobs/' + state.jobId + '/captcha', { method: 'POST', body: fd })
        .then(function () { cap.answered = sentId || null; cap.ignoreUntil = Date.now() + 2500; hideCaptcha(); })
        .catch(function (err) { $('captchaError').textContent = err.message; $('captchaError').hidden = false; });
    });
    $('printBtn').onclick = function () { var w = $('reportFrame').contentWindow; w.focus(); w.print(); };
    $('btnAdvocatePack').onclick = function () {
      if (!state.jobId) return;
      $('btnAdvocatePack').disabled = true;
      api('/api/jobs/' + state.jobId + '/advocate-pack', { method: 'POST' })
        .then(function (r) {
          toast('Advocate opinion pack ready.');
          syncLlmButtons({
            id: state.jobId,
            advocate_pack_ready: !!(r && r.advocate_pack_ready),
            advocate_report_ready: !!(r && r.advocate_report_ready),
            llm_pack_ready: !!$('dlLlmPack') && !$('dlLlmPack').hidden,
            llm_report_ready: !!$('dlLlmReport') && !$('dlLlmReport').hidden
          });
        })
        .catch(function (e) { toast(e.message || 'Could not prepare advocate pack'); })
        .then(function () { $('btnAdvocatePack').disabled = false; });
    };
    $('btnLlmPack').onclick = function () {
      if (!state.jobId) return;
      $('btnLlmPack').disabled = true;
      api('/api/jobs/' + state.jobId + '/llm-pack', { method: 'POST' })
        .then(function (r) {
          toast('LLM review pack ready.');
          syncLlmButtons({
            id: state.jobId,
            llm_pack_ready: !!(r && r.llm_pack_ready),
            llm_report_ready: !!(r && r.llm_report_ready),
            advocate_pack_ready: !!$('dlAdvocatePack') && !$('dlAdvocatePack').hidden,
            advocate_report_ready: !!$('dlAdvocate') && !$('dlAdvocate').hidden
          });
        })
        .catch(function (e) { toast(e.message || 'Could not prepare LLM pack'); })
        .then(function () { $('btnLlmPack').disabled = false; });
    };
    $('btnLlmReport').onclick = function () {
      if (!state.jobId) return;
      $('btnLlmReport').disabled = true;
      api('/api/jobs/' + state.jobId + '/llm-report', { method: 'POST' })
        .then(function (r) {
          toast('LLM reasoned report ready.');
          syncLlmButtons({
            id: state.jobId,
            llm_pack_ready: true,
            llm_report_ready: !!(r && r.llm_report_ready)
          });
        })
        .catch(function (e) { toast(e.message || 'LLM report not available'); })
        .then(function () { $('btnLlmReport').disabled = false; });
    };
    $('deleteBtn').onclick = function () {
      if (!confirm('Delete this case, the report and any uploaded files from this computer?')) return;
      api('/api/jobs/' + state.jobId, { method: 'DELETE' }).then(function () { toast('Deleted.'); goNew(); }).catch(function (e) { toast(e.message); });
    };
    $('dlPdf').addEventListener('click', function (e) {
      if (!state.health.pdf) { e.preventDefault(); toast('PDF is not available on this computer. Use Download report or Print.'); }
    });
    window.addEventListener('hashchange', route);

    api('/api/health').then(function (h) {
      state.health = h; $('devPill').hidden = !h.dev; $('testing').hidden = !h.dev && !/dev=1/.test(location.search);
    }).catch(function () {}).then(function () {
      api('/api/saved-runs').then(function (runs) {
        var sel = $('savedSelect'); sel.innerHTML = '';
        runs.forEach(function (r) { var o = document.createElement('option'); o.value = r.name; o.textContent = 'Doc ' + r.doc + '/' + r.year + ' \u2014 ' + r.sro_name; sel.appendChild(o); });
        if (!runs.length) { var o = document.createElement('option'); o.textContent = 'No saved cases found'; o.value = ''; sel.appendChild(o); }
      }).catch(function () {});
      route();
    });
  }
  init();
})();
