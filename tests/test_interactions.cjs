const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const handlers = {};
const selectors = {};
const storage = new Map();
let confirmation = false;
let scroll;
const context = {
    URL, Date, Number, JSON, setTimeout: () => {},
    location: { pathname: '/', hash: '', search: '', origin: 'http://localhost', href: 'http://localhost/' },
    confirm: () => confirmation,
    sessionStorage: {
        setItem: (key, value) => storage.set(key, value),
        getItem: (key) => storage.get(key) ?? null,
        removeItem: (key) => storage.delete(key),
    },
    window: { scrollY: 400, scrollTo: (options) => { scroll = options; }, addEventListener: (name, callback) => { handlers[name] = callback; } },
    document: { addEventListener: (name, callback) => { handlers[name] = callback; }, querySelectorAll: (selector) => selectors[selector] ?? [] },
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(require('node:path').join(__dirname, '../static/script.js'), 'utf8'), context);

const totals = [{ textContent: '¥12500' }, { textContent: '￥850' }, { textContent: 'unavailable' }];
selectors['.value'] = totals;
context.formatTotals();
assert.deepEqual(totals.map(el => el.textContent), ['¥12,500', '¥850', 'unavailable']);

const classes = new Set();
const buttonAttributes = new Map();
const button = {
    tagName: 'BUTTON', textContent: 'Delete', dataset: {}, style: { width: '' },
    classList: { add: value => classes.add(value), remove: value => classes.delete(value) },
    getBoundingClientRect: () => ({ width: 120 }),
    setAttribute: (key, value) => buttonAttributes.set(key, value),
    removeAttribute: key => buttonAttributes.delete(key),
};
const submitHandlers = [];
const attributes = new Map();
const form = {
    dataset: {}, action: 'http://localhost/delete/1', method: 'post',
    addEventListener: (name, callback) => submitHandlers.push(callback),
    setAttribute: (key, value) => attributes.set(key, value),
    removeAttribute: key => attributes.delete(key),
    querySelectorAll: () => [button],
};
selectors['form[action^="/delete/"]'] = [form];
selectors.form = [form];
context.setupDeleteConfirm();
context.setupFormFeedback();
function submit() {
    const event = { submitter: button, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
    submitHandlers.forEach(callback => callback(event));
    return event;
}
assert.equal(submit().defaultPrevented, true);
assert.equal(form.dataset.submitting, undefined, 'Cancelled deletion must stay usable');
assert.equal(button.textContent, 'Delete');
confirmation = true;
assert.equal(submit().defaultPrevented, false, 'Approved deletion must submit normally');
assert.equal(button.textContent, 'Deleting…');
assert.equal(form.dataset.submitting, 'true');
assert.equal(submit().defaultPrevented, true, 'Repeated submission must be blocked');
selectors['form[data-submitting="true"]'] = [form];
handlers.pageshow();
assert.equal(button.textContent, 'Delete');
assert.equal(button.style.width, '');
assert.equal(form.dataset.submitting, undefined);
assert.equal(buttonAttributes.has('aria-disabled'), false);

context.rememberScrollPosition();
context.restoreScrollPosition();
assert.equal(scroll.top, 400);
assert.equal(storage.size, 0);
scroll = undefined;
context.rememberScrollPosition();
context.location.pathname = '/login';
context.restoreScrollPosition();
assert.equal(scroll, undefined, 'A different page must not inherit the old scroll position');
console.log('Passed: steady currency formatting, cancelled/approved delete, repeat-submit protection, back/forward reset, and same-page scroll restoration.');

// Each new page loads its own language catalog before any interaction runs.
const localized = {
    ...context,
    document: {
        ...context.document,
        getElementById: () => ({ textContent: JSON.stringify({
            "Saving…": "保存中…",
            "Are you sure you want to delete this expense?": "この支出を削除しますか？",
        }) }),
    },
};
vm.createContext(localized);
vm.runInContext(fs.readFileSync(require('node:path').join(__dirname, '../static/script.js'), 'utf8'), localized);
assert.equal(localized.uiText('Saving…'), '保存中…');
assert.equal(localized.uiText('Are you sure you want to delete this expense?'), 'この支出を削除しますか？');
assert.equal(localized.uiText('Unknown message'), 'Unknown message');
console.log('Passed: translated client messages and English fallback.');
