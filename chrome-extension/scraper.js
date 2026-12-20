// Pure scraping functions extracted from the executeScript func in background.js.
// background.js inlines equivalent copies inside the injected func (which runs in
// the page context and cannot import). Keep both in sync when changing parsing logic.
// Parity is enforced by scripts/lint-scraper-parity.py — regex literals via
// check_scraper_parity(), section-anchor strings (PL-3) via check_anchor_strings().

export function isHydrated(textContent) {
  return /\d+\s*%\s*used/i.test(textContent) ||
    (/Your usage/i.test(textContent) && /This week\b[\s\S]*?\d+\s*%/i.test(textContent));
}

// Parse "Resets in X hr Y min" / "Resets in X min" / "Resets Tue 5:00 PM"
// into minutes-from-now. Returns null when the string doesn't match.
export function parseResetMinutes(reset) {
  if (!reset) return null;
  let m;
  // BASE-6 (2026-05-30 review): cap at 31 days like the weekday branch below —
  // an outlier (claude.ai glitch) over the server's reset_minutes bound (44640)
  // would otherwise get the whole POST rejected by the validator.
  m = reset.match(/[Rr]esets? in (\d+) hr (\d+) min/);
  if (m) return Math.min(parseInt(m[1], 10) * 60 + parseInt(m[2], 10), 60 * 24 * 31);
  m = reset.match(/[Rr]esets? in (\d+) min/);
  if (m) return Math.min(parseInt(m[1], 10), 60 * 24 * 31);
  m = reset.match(/[Rr]esets? (Sun(?:day)?|Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?)\s+(\d+):(\d+)\s+(AM|PM)/);
  if (m) {
    const [, weekday, hStr, mnStr, ap] = m;
    const day = weekday.slice(0, 3);
    let h = parseInt(hStr, 10), mn = parseInt(mnStr, 10);
    if (h < 1 || h > 12 || mn < 0 || mn > 59) return null;
    if (ap === 'PM' && h !== 12) h += 12;
    else if (ap === 'AM' && h === 12) h = 0;
    const now = new Date();
    const wdMap = {Sun:0, Mon:1, Tue:2, Wed:3, Thu:4, Fri:5, Sat:6};
    if (!(day in wdMap)) return null;
    let ahead = (wdMap[day] - now.getDay() + 7) % 7;
    if (ahead === 0) {
      const candidate = new Date(now);
      candidate.setHours(h, mn, 0, 0);
      if (candidate <= now) ahead = 7;
    }
    const target = new Date(now);
    target.setDate(now.getDate() + ahead);
    target.setHours(h, mn, 0, 0);
    return Math.min(Math.floor((target - now) / 60000), 60 * 24 * 31);
  }
  return null;
}

// Parse claude.ai/settings/usage page text into structured usage data.
// `textContent`        — document.body.innerText of the usage page
// `extraToggleChecked` — aria-checked state of the Extra usage toggle
export function doScrape(textContent, extraToggleChecked = false) {
  const lines = textContent.split('\n').map(l => l.trim()).filter(l => l.length > 0);
  const meters = [];
  let plan = null;

  // Plan label (e.g. "Max (5x)", "Pro", "Free", "Team").
  // Anchor on full-line equality so banners like "Pro tip:" don't hijack the field.
  for (const line of lines) {
    const pm = line.match(/^(?:Plan:\s*)?((?:Max|Ultra)(?:\s*\([^)]+\))?|Pro|Free|Team|Enterprise)$/);
    if (pm && line.length < 40) { plan = pm[1]; break; }
  }

  // The Usage dialog shows bare percentages, with a separate day marker.
  const heading = lines.findLastIndex(l => /^Your usage(?:\s+(?:Max|Pro|Free|Team|Enterprise|Ultra))?$/i.test(l));
  if (heading >= 0) {
    const labels = new Map([['This week', 'All models'], ['Current session', 'Current session'],
      ['Fable', 'Fable'], ['Sonnet only', 'Sonnet only'], ['Opus', 'Opus']]);
    // Read each row independently. The day marker and percent can span several nodes.
    const rows = lines.slice(heading + 1).join('\n')
      .split(/^(?:Limit resets|Usage credits|Additional features|Extra usage)\b/im)[0]
      .split(/(?=^(?:This week|Current session|Fable|Sonnet only|Opus)\b)/m);
    for (const row of rows) {
      const title = row.match(/^(This week|Current session|Fable|Sonnet only|Opus)\b/);
      if (!title) continue;
      const label = labels.get(title[1]);
      const values = [...row.matchAll(/(?:^|\s)(100|\d{1,2})\s*%(?=\s|$)/g)];
      if (values.length !== 1 || meters.some(m => m.label === label)) continue;
      const stamp = row.match(/\bResets?\s+(?:[a-z]+,?\s+\d{1,2}:\d{2}\s+[AP]M|in\s+(?:\d+ hr\s+)?\d+ min)/i);
      const reset = stamp ? stamp[0].replace(',', '').replace(/\s+/g, ' ') : null;
      meters.push({label, pct: Number(values[0][1]), reset});
    }
    return {meters, plan, _timestamp: Math.floor(Date.now() / 1000)};
  }

  // ── Section 1: Plan usage limits ─────────────────────────────────
  const planStart = lines.findIndex(l => l === 'Plan usage limits');
  const planEnd   = lines.findIndex((l, i) =>
    i > planStart && /^(Additional features|Last updated:|Extra usage|Usage credits)/.test(l));
  const planRange = [planStart >= 0 ? planStart + 1 : 0, planEnd >= 0 ? planEnd : lines.length];

  for (let i = planRange[0]; i < planRange[1]; i++) {
    const pctMatch = lines[i].match(/^(\d+)\s*%\s*used$/i);
    if (!pctMatch) continue;
    const pct   = Math.min(100, Math.max(0, parseInt(pctMatch[1], 10)));
    // A model may have its own reset, share the weekly reset, or
    // have no reset yet. Never borrow the preceding meter's text.
    const prev = lines[i - 1] || '';
    const reset = /^resets?\b/i.test(prev) ? prev : null;
    const hint = /^(?:starts? when|not started|no usage yet)\b/i.test(prev);
    const index = i - (reset || hint ? 2 : 1);
    if (index < planRange[0]) continue;
    const label = lines[index];
    // Without the plan heading require an explicit row boundary.
    if (planStart < 0 && !reset && !hint) continue;
    if (!label || label.length > 128 ||
        /^(?:Weekly limits|Plan usage limits|Learn more|Resets?\b|\d+\s*%\s*used)/i.test(label)) continue;
    meters.push({pct, label, reset});
  }

  // ── Section 2: Additional features ───────────────────────────────
  const addlStart = lines.findIndex(l => /^Additional features$/i.test(l));
  const addlEnd   = lines.findIndex((l, i) =>
    i > addlStart && /^(Extra usage|Usage credits|Last updated:)/.test(l));
  if (addlStart >= 0) {
    const end = addlEnd >= 0 ? addlEnd : lines.length;
    for (let i = addlStart + 1; i < end; i++) {
      const countMatch = lines[i].match(/^(\d+)\s*\/\s*(\d+)$/);
      if (!countMatch) continue;
      const count = parseInt(countMatch[1], 10);
      const total = parseInt(countMatch[2], 10);
      const pct   = Math.min(100, total > 0 ? Math.round(count / total * 100) : 0);
      const label = i >= 2 ? lines[i - 2] : null;
      if (!label || /^(Additional features|Learn more)/i.test(label)) continue;
      meters.push({count, total, pct, label, reset: null});
    }
  }

  // ── Section 3: Extra usage ────────────────────────────────────────
  const extraStart = lines.findIndex(l => l === 'Extra usage' || l === 'Usage credits');
  if (extraStart >= 0 && extraToggleChecked) {
    let spent = null, balance = null, pct = null, reset = null;
    for (let i = extraStart + 1; i < lines.length; i++) {
      if (/^Last updated:/.test(lines[i])) break;
      const spentMatch = lines[i].match(/^(\$[\d,.]+)\s*spent$/i);
      if (spentMatch) { spent = spentMatch[1]; continue; }
      const pctMatch = lines[i].match(/^(\d+)\s*%\s*used$/i);
      if (pctMatch) {
        pct   = Math.min(100, Math.max(0, parseInt(pctMatch[1], 10)));
        reset = i >= 1 && /[Rr]esets?/.test(lines[i - 1]) ? lines[i - 1] : null;
        continue;
      }
      const balMatch = lines[i].match(/^(\$\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?)$/);
      if (balMatch && i + 1 < lines.length && /Current balance/i.test(lines[i + 1])) {
        balance = balMatch[1];
      }
    }
    if (pct !== null || spent !== null) {
      meters.push({label: 'Extra usage', pct: pct ?? 0, spent, balance, reset});
    }
  }

  // L-2 (pass-17, tightened pass-18 PF-1): if meters is empty AND the page
  // text contains the actual usage-meter pattern "<N>% used", the scrape
  // ran on a page that probably HAD usage data but our English anchors
  // (`Plan usage limits`, `Additional features`, etc.) didn't match —
  // most likely a translated locale. The previous predicate `/\d+\s*%/`
  // fired on marketing copy and footer text; anchoring on `% used` is the
  // pattern claude.ai actually emits for meters.
  const _parse_failure = (meters.length === 0 && /\d+\s*%\s*used/i.test(textContent))
      ? 'locale_or_layout' : null;

  return {
      meters, plan,
      _timestamp: Math.floor(Date.now() / 1000),
      ...(_parse_failure && { _parse_failure }),
  };
}
