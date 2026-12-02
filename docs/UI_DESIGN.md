# UI Design

The interface is an operations console for accounts-payable reviewers. People spend hours in it, so it favours
legibility, density and calm over decoration. Mockups live on a Design canvas: Overview, Documents and Invoice
review. Those mockups were then implemented in `frontend/`.

## Principles

1. **The review screen is the product.** The one bold element is the side-by-side review: the real source page
   (rendered by `GET /api/v1/documents/{id}/pages/{n}/preview`) next to the extracted fields. Every field shows its
   confidence and, on focus or when it fails validation, the exact text it was read from. Everything else stays
   quiet.
2. **Colour carries meaning only.** One indigo accent marks actions and the current location. Green, amber, red
   and blue mean completed, needs review, failed/error and processing, and nothing else. Issue bars use the same
   mapping: red for arithmetic errors, amber for review, grey for informational.
3. **Figures are typeset as figures.** IBM Plex Mono with tabular numerals for amounts, counts, durations,
   invoice numbers and issue codes keeps columns aligned and makes digits easy to compare. Interface text uses IBM
   Plex Sans. Both are self-hosted (`@fontsource`), so the app makes no third-party font requests.
4. **Structure is information.** KPIs share one divided strip, not a row of identical cards. Tables are flush
   inside panels. Radii differ by role: panels 10 px, controls 7 px, status pills fully rounded.
5. **Words say what happens.** Buttons name their result ("Save and re-validate", "Approve as is", "Compare
   documents", "Retry failed jobs"). Errors say what went wrong and what to do. Empty states invite the next action.

## Tokens (`frontend/app/globals.css`)

| Token | Value | Use |
|---|---|---|
| `--bg` | `#f5f6f8` | page ground |
| `--surface` | `#ffffff` | panels, sidebar, top bar |
| `--ink` / `--ink-2` / `--muted` | `#172033` / `#3f4a5c` / `#5b6577` | text (all ≥ 4.5:1 on white and on the ground) |
| `--accent` | `#4338ca` | primary actions, active navigation, focus ring |
| `--ok` / `--warn` / `--err` / `--info` | `#067647` / `#b54708` / `#b42318` / `#175cd3` | status text on their soft backgrounds |
| `--r-panel` / `--r-control` | 10 px / 7 px | corner radii |

## Accessibility and quality floor

* Real `<button>`, `<a>`, `<label>`/`<input>` and `<select>` elements, with `aria-label` on icon-only buttons. Tabs
  use `role="tab"` and `aria-selected`. Progress bars expose `aria-valuenow`. Validation errors are announced with
  `role="alert"`.
* A visible 2 px focus ring on every interactive element (`:focus-visible`).
* Responsive layout: the sidebar stacks above the content on narrow screens, wide tables scroll inside their
  panel, and the review view collapses to a single column.
* `prefers-reduced-motion` disables the progress transition and the loading shimmer.
* Search snippets are rendered as text segments, never as HTML, which keeps them XSS-safe.
