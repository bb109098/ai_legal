const assert = require('assert');
const { runPlan } = require('./viewchitta_filler.js');

function makeSelect(id, options, onChange) {
  return { id, value: '', options: options.map(([value, text]) => ({ value, text })), onChange };
}
function makeDoc(elements) {
  const map = {};
  elements.forEach((e) => { map[e.id] = e; });
  return { getElementById: (id) => map[id] || null, map };
}
const $ = (el) => ({ trigger: () => { if (el.onChange) el.onChange(el); } });

(async () => {
  const touched = [];
  const doc = makeDoc([
    { id: 'formType', value: 'Chitta' },
    makeSelect('district', [['', 'Please Select'], ['15', 'Tiruchirappalli']]),
    makeSelect('taluk', [['', 'Please Select'], ['02', 'Lalgudi']]),
    makeSelect('village', [['', 'Please Select'], ['742/R', 'Neikuppai (S)'], ['743/R', 'Neikuppai (N)']]),
    { id: 'surveyno', value: '' },
    makeSelect('subdvnno', [['', 'Please Select'], ['1', '1'], ['2', '2']]),
    { id: 'mobileno', value: '', focus() { touched.push('mobile-focus'); } },
    { id: 'otp', value: '' },
    { id: 'captEntr', value: '' },
  ]);
  const plan = {
    form_type: 'Chitta',
    steps: [
      { field: 'district', text: 'Tiruchirappalli' },
      { field: 'taluk', text: 'Lalgudi' },
      { field: 'village', text: 'Neikuppai (S)' },
      { field: 'surveyno', typed: '100' },
      { field: 'subdvnno', text: '1' },
    ],
  };
  const r = await runPlan(doc, $, plan, { gap: 1, tries: 2 });
  assert.strictEqual(r.ok, true, JSON.stringify(r));
  assert.strictEqual(doc.map.village.value, '742/R');
  assert.strictEqual(doc.map.surveyno.value, '100');
  assert.strictEqual(doc.map.subdvnno.value, '1');
  assert.strictEqual(doc.map.otp.value, '');
  assert.strictEqual(doc.map.captEntr.value, '');
  assert.strictEqual(doc.map.mobileno.value, '');

  const wrongPage = await runPlan(makeDoc([{ id: 'formType', value: 'TSLR' }]), $, plan, { gap: 1, tries: 1 });
  assert.strictEqual(wrongPage.ok, false);

  const evil = await runPlan(doc, $, { form_type: 'Chitta', steps: [{ field: 'captEntr', typed: 'abcd' }] }, { gap: 1, tries: 1 });
  assert.strictEqual(evil.ok, false);
  assert.strictEqual(doc.map.captEntr.value, '');

  const ambiguous = await runPlan(doc, $, { form_type: 'Chitta', steps: [{ field: 'village', text: 'Neikuppai' }] }, { gap: 1, tries: 1 });
  assert.strictEqual(ambiguous.ok, false);
  console.log('filler_test OK');
})().catch((e) => { console.error(e); process.exit(1); });
