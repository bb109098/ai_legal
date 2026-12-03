/*
 * ViewChitta filler (paste in the browser console or save as a bookmarklet on the eServices ViewChitta page).
 *
 * Fills ONLY the location boxes (district .. sub-division) from a plan made by
 * engines/engine_r/tngis_public_codes.py::build_viewchitta_fill_plan, then stops.
 *
 * HARD RULES (enforced in code below):
 *   - Never touches the mobile number, Get OTP, OTP, captcha, or submit controls. The person types those.
 *   - Never reads, solves, or sends a captcha or OTP anywhere.
 *   - Refuses to run if the page is not the plan's form type.
 *
 * Usage on the page:  window.__VC_PLAN = {...plan json...}; then paste this file.
 */
(function (root) {
  'use strict';

  var HUMAN_ONLY = ['mobileno', 'otp', 'captEntr', 'getotp', 'verifyotp', 'fin_sub_btn'];

  function norm(s) { return String(s == null ? '' : s).toLowerCase().replace(/[^a-z0-9\u0b80-\u0bff]+/g, ''); }

  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  function findOption(sel, text) {
    var want = norm(text), opts = sel.options || [], exact = null, loose = [];
    for (var i = 0; i < opts.length; i++) {
      var o = norm(opts[i].text);
      if (!o) continue;
      if (o === want) { exact = opts[i]; break; }
      if (o.indexOf(want) >= 0 || want.indexOf(o) >= 0) loose.push(opts[i]);
    }
    if (exact) return { option: exact };
    if (loose.length === 1) return { option: loose[0] };
    return { error: loose.length ? 'more than one option matches "' + text + '"' : 'no option "' + text + '"' };
  }

  async function waitForOptions(doc, id, tries, gap) {
    for (var i = 0; i < tries; i++) {
      var el = doc.getElementById(id);
      if (el && el.options && el.options.length > 1) return el;
      await sleep(gap);
    }
    return doc.getElementById(id);
  }

  function fire(el, $) {
    if ($) { $(el).trigger('change'); return; }
    el.dispatchEvent(new root.Event('change', { bubbles: true }));
  }

  async function runPlan(doc, $, plan, opts) {
    opts = opts || {};
    var gap = opts.gap == null ? 400 : opts.gap, tries = opts.tries == null ? 25 : opts.tries;
    var log = [];
    var ft = doc.getElementById('formType');
    if (!ft || ft.value !== plan.form_type) {
      return { ok: false, stopped: 'page form type is "' + (ft ? ft.value : 'missing') + '", plan needs "' + plan.form_type + '"', log: log };
    }
    for (var i = 0; i < plan.steps.length; i++) {
      var st = plan.steps[i];
      if (HUMAN_ONLY.indexOf(st.field) >= 0) {
        return { ok: false, stopped: 'plan tried to fill a human-only field: ' + st.field, log: log };
      }
      var el = await waitForOptions(doc, st.field, st.typed != null ? 1 : tries, gap);
      if (!el) return { ok: false, stopped: 'field not found: ' + st.field, log: log };
      if (st.typed != null) {
        el.value = String(st.typed);
        fire(el, $);
        log.push(st.field + ' typed');
        await sleep(gap);
        continue;
      }
      var hit = findOption(el, st.text);
      if (hit.error) return { ok: false, stopped: st.field + ': ' + hit.error, log: log };
      el.value = hit.option.value;
      fire(el, $);
      log.push(st.field + ' = ' + hit.option.text.trim());
      await sleep(gap);
    }
    var mob = doc.getElementById('mobileno');
    if (mob && mob.focus) mob.focus();
    return { ok: true, stopped: 'location filled; person must now enter mobile, OTP and captcha and press submit', log: log };
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { runPlan: runPlan, findOption: findOption, HUMAN_ONLY: HUMAN_ONLY };
  } else if (root.__VC_PLAN && root.document) {
    runPlan(root.document, root.jQuery || root.$ || null, root.__VC_PLAN).then(function (r) {
      console.log('[viewchitta-filler]', r);
      if (root.alert) root.alert(r.ok ? 'Filled. Now enter mobile, OTP and captcha yourself.' : 'Stopped: ' + r.stopped);
    });
  }
})(typeof window !== 'undefined' ? window : globalThis);
