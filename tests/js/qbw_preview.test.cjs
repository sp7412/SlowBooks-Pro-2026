// Browser-side readiness report using synthetic staging counts only.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../app/static/js/iif.js'), 'utf8');
const claims = {
    format: 'slowbooks-synthetic-preview-v1', postable: false,
    native_compatible: false, record_multiset_match: true, sha256: '00'.repeat(32),
    tables: 5, accounts: 2, journals: 1, posting_lines: 2,
    records: 10, unmapped_records: 3, application_links: 1,
};

function panel() {
    const elements = {};
    const root = {
        headerResult: { versionSeen: true },
        querySelector(selector) {
            if (selector === '[aria-busy="true"]') return Object.values(elements).find(e => e.busy);
            return elements[selector];
        },
    };
    for (const name of ['file', 'report', 'stage', 'header', 'books', 'save']) {
        elements['#qbw-' + name] = {
            closest: () => root,
            setAttribute(key, value) { if (key === 'aria-busy') this.busy = value === 'true'; },
        };
    }
    elements['#qbw-file'].files = [{ arrayBuffer: async () => new ArrayBuffer(0) }];
    const API = {};
    const preview = vm.runInNewContext(source + '\nQBWPreview', {
        API, crypto: { subtle: { digest: async () => new Uint8Array(32) } },
    });
    const attach = (data, size = 500) => {
        const input = elements['#qbw-report'];
        input.files = data ? [{ size, text: async () => JSON.stringify(data) }] : [];
        return preview.attach(input);
    };
    return { root, API, preview, attach, stage: elements['#qbw-stage'], save: elements['#qbw-save'] };
}

test('a matching row total cannot excuse impossible journal and account counts', async () => {
    const { root, attach, stage } = panel();
    for (const counts of [
        { journals: 0, posting_lines: 3 },
        { journals: 2, posting_lines: 1 },
        { accounts: 0, unmapped_records: 7 },
    ]) {
        await attach(claims);
        assert.equal(root.stageResult.journals, 1);
        await attach({ ...claims, ...counts });
        assert.equal(root.stageResult, null);
        assert.match(stage.textContent, /No records checked/);
    }
    await attach({ ...claims, journals: 0, posting_lines: 0, records: 7 });
    assert.equal(root.stageResult.journals, 0);
});

test('clearing a report or selecting an oversized one removes stale counts', async () => {
    const { root, attach, stage } = panel();
    await attach(claims);
    await attach(null);
    assert.equal(root.stageResult, null);
    assert.match(stage.textContent, /No report selected/);
    await attach(claims, 8193);
    assert.match(stage.textContent, /8 KiB/);
    assert.equal(root.stageResult, null);
});

test('downloads wait for both report matching and the current company check', async () => {
    const { root, API, preview, attach, save } = panel();
    let finish;
    API.get = () => new Promise(resolve => { finish = resolve; });
    const checking = preview.check({ closest: () => root });
    assert.equal(save.disabled, true);
    await attach(claims);
    assert.equal(save.disabled, true);
    finish({ basis: 'accrual', as_of: '2026-12-01', rows: [{ status: 'pass' }] });
    await checking;
    assert.equal(root.checkResult.pass, 1);
    assert.equal(save.disabled, false);
    const matching = attach(claims);
    assert.equal(save.disabled, true);
    await matching;
    assert.equal(save.disabled, false);
});

test('changing company files clears stale progress after a failed file read', async () => {
    const { root, preview, attach, save, stage } = panel();
    const matching = attach(claims);
    const company = root.querySelector('#qbw-file');
    let fail;
    company.files = [{
        name: 'test.qbw', size: 4096,
        slice: () => ({ arrayBuffer: () => new Promise((_, reject) => { fail = reject; }) }),
    }];
    const reading = preview.inspect(company);
    await matching;
    assert.equal(save.disabled, true);
    assert.equal(root.stageResult, null);
    assert.match(stage.textContent, /No records checked/);
    fail(new Error('read failed'));
    await reading;
    assert.equal(save.disabled, false);
    assert.match(root.querySelector('#qbw-header').textContent, /Cannot read/);
});

test('an unavailable Books Check cannot leave an earlier result in the report', async () => {
    const { root, API, preview, save } = panel();
    root.checkResult = { pass: 3 };
    API.get = async () => { throw new Error('unavailable'); };
    const button = { closest: () => root };
    await preview.check(button);
    assert.equal(root.checkResult, null);
    assert.equal(save.disabled, false);
    assert.equal(button.disabled, false);
});
