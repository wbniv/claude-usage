# Privacy Policy — Claude Usage Tracker

**Last updated: 2026‑12‑20**

## What data is collected

The Claude Usage Tracker browser extension (Chrome or Firefox) reads your Claude.ai usage meters from `claude.ai/settings/usage` using your existing logged-in browser session.

The data collected is:

- Usage percentages for each meter (All models, Fable when included, etc.)
- Meter reset times
- Your Claude plan name (e.g. "Max", "Pro")

## Where data goes

The browser extension sends its data only to `http://127.0.0.1:<port>` — a local Python server running on your computer — and written under `~/.cache/claude-usage/`. The server picks the first free port in 7331-7340 and records its choice in `~/.cache/claude-usage/port`; the browser extension probes that range to discover it.

By default usage stays on this computer. Optional Homeboard sharing on Linux sends meter IDs, percentages or counts, totals, timing, pacing thresholds, failure count, service status and, while the readings have stopped, a one-word reason such as `signed_out` to one chosen local display over TLS. It excludes identity, billing, plan, prompts and raw cache contents. Anyone viewing the screen can see usage. Login sharing continues across account changes until stopped.

The sender stores the display address, certificate fingerprint and random credential at `~/.local/state/homeboard-tv/claude-display.json` (owner only). Run `claude-usage-homeboard --forget` and choose **Stop sharing** on the TV to remove the pairing. Do this before changing accounts or uninstalling.

## What is stored

- `~/.cache/claude-usage/usage.json` — usage data, inferred per-meter period lengths (`_period_lengths`: integer minutes-per-meter-label, used for pacing-based color thresholds), consecutive-scrape-failure counter (`_scrape_fail_count`), and Anthropic public status-page snapshot (`_anthropic_status`: incident indicator + description). Updated every 7 minutes.
- `~/.cache/claude-usage/health.json` — what is wrong right now, since when, and the text the panels show. Rewritten every 30 seconds, readable by you only.
- `$XDG_RUNTIME_DIR/claude-usage-homeboard.json` — with Homeboard sharing: the TV's address and whether it is connected. Gone after logout.
- `~/.local/share/icons/hicolor/{48,64,96,128,256}x{N}/apps/claude-usage.png` — generated dock icon, emitted at each hicolor size so the XDG icon-theme lookup always picks the live ring-painted version regardless of what size the dock requests
- GSettings (`org.indri.claude-usage`, GNOME) / KConfig + `~/.config/claude-usage/config.json` (KDE) — user color and threshold preferences
- `chrome.storage.local` (Chrome) / `browser.storage.local` (Firefox) — fallback copy of the last fetch, used only when the local server is not running

## Permissions used

| Permission | Why |
|------------|-----|
| `scripting` | Inject a script into the usage tab to read the meter values from the DOM |
| `alarms` | Schedule a fetch every 7 minutes |
| `storage` | Store a fallback copy of usage data when the local server is unavailable |
| `webNavigation` | Detect when you open `claude.ai/settings/usage` in a normal tab, so it can be scraped without opening a background tab |
| `idle` | Detect resume-from-suspend so usage refreshes promptly after the machine wakes |
| `https://claude.ai/settings/usage*` | Read the usage page |
| `https://status.claude.com/api/v2/*` | Poll Anthropic's public status page for outage detection (no auth, no token cost) |
| `http://127.0.0.1:7331-7340/*` | Discover and post data to the local server (one of these ports, chosen at server startup) |

## Contact

Will Norris — will@biohack.net
