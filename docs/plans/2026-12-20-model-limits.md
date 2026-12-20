# Report the model limits present on this account

2026‑12‑20 · [Desktop indicator](../../MANUAL.md) · GNOME, KDE and macOS

[Anthropic’s usage guide](https://support.claude.com/en/articles/9797557-usage-limit-best-practices)
describes All models and an optional separate Fable weekly limit. Even the
five-hour row can be absent on verified Ultra accounts. The
[Fable plan guide](https://support.claude.com/en/articles/15424964-claude-fable-models-on-your-plan)
explains which plans include Fable. Its consumption also counts toward the
shared week. There is no documented universal Sonnet row or one row per model.

## Review

Applying the [Cooper filter](/home/will/docs/howtos/alan-cooper-design-filter.md),
a person glancing at the panel wants to know which allowance is close to its
limit. Assuming every account has Sonnet hides the relevant limit. Guessing
Fable from the shared total can produce a false alarm. Preserve the reported
percentages independently, including explicit zero. Show no invented readings.

Example of a Max account with two weekly readings, using synthetic values.

```text
  Current session    18%   resets in 02:12
✴ All models         32%   resets Thu 12:00
  Fable              46%   resets Thu 12:00
```

```mermaid
flowchart LR
  U[Settings → Usage] --> R[Read each labeled limit and optional reset]
  R --> P[Show all reported rows in popup and selector]
  R --> T[Tooltip with model readings]
  T --> D[Outer ring All models · inner Fable if present]
```

Keep the existing interactions. Give Fable a stable place on the inner ring
even when another model reports a higher percentage. If absent, use Sonnet,
then another reported model. A zero draws no arc. Keep the saved ring color.
Use the reported label for selection and any reset that belongs to that row.
KDE falls back to All models when a saved label disappears. Keep a copy of
the base star next to the icon generator so KDE can draw the rings without
installing a GNOME extension.

The active extension reads page text. The experimental API mapper is not a
source of live data. Do not assume a private API field name.

Verify the shared week alone, a missing five-hour limit, Fable with and without
a reset, multiple models including Sonnet at zero, and a subsequent refresh
without Fable. Compare the installed indicator against the signed-in
[Usage page](https://claude.ai/settings/usage) when a reading is available.
