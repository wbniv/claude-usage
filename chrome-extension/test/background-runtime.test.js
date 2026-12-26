// Service-worker runtime regressions (2026-05-30 review). Drives the real
// background.js functions in a vm sandbox with a STATEFUL storage mock and a
// stubbed claude-usage server:
//
//   • BASE-2 — a successful full-scrape post must drop the offline buffer
//     (`claude_usage`); otherwise a later fetchUsage flush re-posts the stale
//     buffer and the server's ordering-blind merge regresses _timestamp/meters.
//   • BASE-3 — the orphan-tab sweep must close a background scrape tab that a
//     prior fetch created but died before recording (stale pending marker), and
//     must NOT sweep by URL when there's no pending marker (user tabs safe).

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const SRC = readFileSync(join(__dirname, '..', 'background.js'), 'utf8');

// Run background.js in a fresh context with a stateful storage mock and a
// stubbed server. `postOk` toggles the /update POST outcome. The server port
// is pre-seeded fresh so getServerUrl() returns it without probing.
function makeContext({ store = {}, postOk = true, orphans = [], reusable = [],
                      scrapeMeters = [{ pct: 5, label: 'Current session', reset_minutes: 100 }],
                      navError = false } = {}) {
  const storage = { serverPort: { port: 7331, cachedAt: Date.now() }, ...store };
  const local = {
    get: async (keys) => {
      if (keys == null) return { ...storage };
      const out = {};
      for (const k of (Array.isArray(keys) ? keys : [keys])) {
        if (k in storage) out[k] = storage[k];
      }
      return out;
    },
    set: async (obj) => { Object.assign(storage, obj); },
    remove: async (keys) => {
      for (const k of (Array.isArray(keys) ? keys : [keys])) delete storage[k];
    },
  };
  const noop = () => {};
  const listener = { addListener: noop, removeListener: noop };
  const removeCalls = [];
  const meta = { executeScriptCalls: 0 };
  const updateResp = {
    ok: postOk, status: postOk ? 200 : 503,
    headers: { get: (k) => (k === 'x-claude-usage-server' ? '1.0.0' : null) },
    text: async () => '', json: async () => ({}),
  };
  const context = {
    chrome: {
      runtime: { getManifest: () => ({ version: '0.0.0-test' }), onInstalled: listener, onStartup: listener },
      alarms: { create: noop, clear: async () => {}, getAll: async () => [], onAlarm: listener },
      storage: { local },
      action: { setTitle: async () => {}, onClicked: listener },
      tabs: {
        create: async () => ({ id: 1 }), get: async () => ({}),
        // The orphan sweep queries with {active:false}; the reusable-tab lookup
        // queries without it. Differentiate so we can exercise both.
        query: async (opts) => ((opts && opts.active === false) ? orphans : reusable),
        remove: async (id) => { removeCalls.push(id); },
        onUpdated: listener, onActivated: listener,
      },
      webNavigation: {
        onCompleted: listener, onHistoryStateUpdated: listener,
        // navError: fire the error callback the instant the load-wait registers
        // it, so the created-tab Promise rejects (exercises the DIFF-3 guard).
        onErrorOccurred: navError
          ? { addListener: (cb) => cb({ tabId: 1, frameId: 0, error: 'net::ERR_TEST' }), removeListener: noop }
          : listener,
      },
      scripting: {
        executeScript: async () => {
          meta.executeScriptCalls++;
          return [{ result: { meters: scrapeMeters, plan: 'Pro', _timestamp: 999 } }];
        },
      },
      idle: { onStateChanged: listener },
    },
    // Only /update POSTs hit the (stubbed) server; STATUS_URL / probes fail
    // fast so the test stays offline and quick.
    fetch: async (url) => {
      if (typeof url === 'string' && url.includes('/update')) return updateResp;
      throw new Error('stubbed: offline');
    },
    console: { log: noop, warn: noop, error: noop },
    AbortController: globalThis.AbortController,
    setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout,
    Date: globalThis.Date, Math: globalThis.Math, Object: globalThis.Object,
    Array: globalThis.Array, String: globalThis.String, Number: globalThis.Number,
    Boolean: globalThis.Boolean, JSON: globalThis.JSON, Promise: globalThis.Promise,
    Error: globalThis.Error, TextDecoder: globalThis.TextDecoder, TextEncoder: globalThis.TextEncoder,
    URL: globalThis.URL, URLSearchParams: globalThis.URLSearchParams,
  };
  vm.createContext(context);
  vm.runInContext(SRC, context, { filename: 'background.js' });
  return { context, storage, removeCalls, meta };
}

describe('background.js — offline buffer supersede (BASE-2)', () => {
  it('clears a stale offline buffer after a successful full-scrape post', async () => {
    const { context, storage } = makeContext({
      store: {
        // A stale buffer left over from an earlier failed post.
        claude_usage: { meters: [{ pct: 1, label: 'old' }], _timestamp: 1, _buffered_at: 1 },
      },
      postOk: true,
    });
    await context.scrapeAndPost(1);
    assert.equal('claude_usage' in storage, false,
      'a successful post must drop the superseded offline buffer');
    assert.ok(storage._last_scrape_ts > 0, '_last_scrape_ts stamped on the scrape');
  });

  it('writes the offline buffer when the post fails', async () => {
    const { context, storage } = makeContext({ postOk: false });
    await context.scrapeAndPost(1);
    assert.equal('claude_usage' in storage, true,
      'a failed post must buffer the scrape for later flush');
    assert.equal(storage.claude_usage.meters[0].label, 'Current session',
      'buffer holds the just-scraped meters');
  });
});

describe('background.js — orphan scrape-tab recovery (BASE-3)', () => {
  const usageTab = (id, active) =>
    ({ id, active, status: 'complete', url: 'https://claude.ai/settings/usage' });

  it('closes an orphaned background usage tab when the pending marker is stale', async () => {
    const { context, storage, removeCalls } = makeContext({
      store: { _scrape_tab_pending: Date.now() - 60_000 },   // stale (> 30 s)
      orphans: [usageTab(99, false)],
      reusable: [usageTab(5, undefined)],  // reusable tab → skip create + 30 s load-wait
      postOk: true,
    });
    await context.fetchUsage();
    assert.ok(removeCalls.includes(99), 'the orphaned background scrape tab is closed');
    assert.equal(storage._scrape_tab_pending, null, 'pending marker cleared after recovery');
  });

  it('does NOT sweep by URL when there is no pending marker (user tabs safe)', async () => {
    const { context, removeCalls } = makeContext({
      orphans: [usageTab(99, false)],
      reusable: [usageTab(5, undefined)],
      postOk: true,
    });
    await context.fetchUsage();
    assert.equal(removeCalls.includes(99), false,
      'no pending marker → no URL-based orphan sweep');
  });
});

describe('background.js — scrape edge cases (DIFF-2, DIFF-3)', () => {
  it('stamps _last_scrape_ts even when the scrape returns no meters (DIFF-2)', async () => {
    // The empty-meters path returns early; the fix sets _last_scrape_ts BEFORE
    // that return, so a logged-out user still debounces idle-wake / auto-scrape.
    const { context, storage } = makeContext({ scrapeMeters: [], postOk: true });
    await context.scrapeAndPost(1);
    assert.ok(storage._last_scrape_ts > 0,
      'a zero-meter scrape still records the scrape time (debounce holds)');
  });

  it('aborts the scrape when the created tab hits a navigation error (DIFF-3)', async () => {
    // No reusable tab → fetchUsage creates one; the nav fails (onErrorOccurred),
    // so the load-wait rejects before any executeScript runs and the tab is
    // cleaned up — independent of tab.url, which the dropped 'tabs' perm hides.
    const { context, removeCalls, meta } = makeContext({
      reusable: [], navError: true, postOk: true,
    });
    await context.fetchUsage();
    assert.equal(meta.executeScriptCalls, 0,
      'scrape is not run against the error page');
    assert.ok(removeCalls.includes(1),
      'the failed scrape tab (id 1) is cleaned up in the finally');
  });
});

describe('background.js — says why a check found nothing', () => {
  const check = async (url, options = {}) => {
    const { context } = makeContext({ scrapeMeters: [], ...options });
    const posts = [];
    const send = context.fetch;
    context.fetch = async (to, init) => {
      if (String(to).includes('/update')) posts.push(JSON.parse(init.body));
      return send(to, init);
    };
    context.chrome.webNavigation.getFrame = async () => (url ? { url } : null);
    await (options.navError ? context.fetchUsage() : context.scrapeAndPost(1));
    return posts.at(-1);
  };

  it('reports the sign-in and sign-out pages, and only the code', async () => {
    for (const url of ['https://claude.ai/login?from=logout&reauth=1&returnTo=%2Fsettings%2Fusage',
                       'https://claude.ai/logout?involuntary=1', 'https://claude.ai/login']) {
      const post = await check(url);
      assert.equal(post._problem, 'signed_out');
      assert.equal(JSON.stringify(post).includes('claude.ai/'), false);
    }
  });

  it('tells a changed page from one that never opened', async () => {
    assert.equal((await check('https://claude.ai/settings/usage'))._problem, 'page_changed');
    assert.equal((await check('https://claude.ai/loginhelp'))._problem, 'page_changed');
    assert.equal((await check(null, { navError: true }))._problem, 'page_unreachable');
  });

  it('sends no problem with a good reading', async () => {
    const post = await check('https://claude.ai/settings/usage',
      { scrapeMeters: [{ pct: 5, label: 'Current session' }] });
    assert.equal('_problem' in post, false);
  });
});

it('the injected scraper reads Fable and All models independently', async () => {
  const {context} = makeContext();
  context.location ??= new URL('https://claude.ai/settings/usage');
  context.document = {
    body: {innerText: [
      'Max', 'Plan usage limits', 'Current session', 'Resets in 20 min', '10% used',
      'Weekly limits', 'All models', '32% used', 'Fable', 'Resets Fri 5:00 PM', '46% used',
    ].join('\n')},
    querySelector: () => null,
  };
  let reading;
  context.chrome.scripting.executeScript = async ({func, args}) => {
    reading = await func(...args);
    return [{result: reading}];
  };
  await context.scrapeAndPost(1);
  assert.deepEqual(Array.from(reading.meters, m => [m.label, m.pct, m.reset]), [
    ['Current session', 10, 'Resets in 20 min'], ['All models', 32, null],
    ['Fable', 46, 'Resets Fri 5:00 PM'],
  ]);
});

it('reads the Usage dialog after redirect, excluding the sidebar, reset offers and credits', async () => {
  const {context} = makeContext();
  assert.equal(context.usagePage('https://claude.ai/new#settings/usage'), true);
  assert.equal(context.usagePage('https://claude.ai/new#settings/billing'), false);
  assert.equal(context.usagePage('https://claude.ai/new'), false);
  context.location = new URL('https://claude.ai/new#settings/usage');
  context.location ??= new URL('https://claude.ai/settings/usage');
  context.document = {
    body: {innerText: ['Private conversation', 'Fable', '50%', 'Your usage', 'Max',
      'Limit hit.', 'Current session', 'Paused until your week resets', '0%',
      'This week', 'Resets Tuesday 1:00 PM', 'Now: day 6 of 7', '100%',
      'Limit resets', 'Fable reset · 2', 'Reset for free', 'Usage credits', '0 credits'].join('\n')},
    querySelector: () => null,
  };
  let reading;
  context.chrome.scripting.executeScript = async ({func, args}) => {
    reading = await func(...args);
    return [{result: reading}];
  };
  await context.scrapeAndPost(1);
  assert.deepEqual(Array.from(reading.meters, m => [m.label, m.pct, m.reset]), [
    ['Current session', 0, null], ['All models', 100, 'Resets Tuesday 1:00 PM'],
  ]);
  assert.ok(context.parseResetMinutes('Resets Tuesday 1:00 PM') > 0);
});
