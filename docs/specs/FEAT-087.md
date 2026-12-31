# FEAT-087 — Grid rebuilt: every row reachable, one scroll axis, searchable

**Phase:** P8 (audit remediation, post-delivery)
**Feature:** FEAT-087 (`timetable/ui/grid.py`, `app.main`'s window sizing)
**Upstream deps:** FEAT-020 (`generate_teacher_view` / `generate_class_view`,
unmodified), FEAT-050 §2.2, which this supersedes.
**Downstream gates:** none.

---

## 1. Goal

Reported by the user, twice: the Grid tab **showed about 8 rows top to bottom
with no way to scroll**, and *"in class-wise grid class 10B is missing"*.

All 26 teacher rows and all 18 class rows were being built — the rows were never
lost. Everything past the window edge was clipped with no scrollbar, so the last
classes (9-A, 9-B, 10-A, **10-B**) could not be reached at all.

## 2. Root causes (three, compounding)

1. **A scrollable `Column` can only scroll when its height is bounded, and
   `expand=True` takes effect only when the direct parent is a
   `Column`/`Row`/`View`/`Page`.** Every other tab returns its scrolling
   `Column` as the top-level control, so `TabBarView` bounds it directly.
   `build_grid_with_toggle` alone nested its scroller one level down without
   `expand`, so it grew to the full table height and clipped.
2. **`ft.DataTable` renders its rows as one indivisible widget.** Even once
   bounded, a scroller wrapping a DataTable has nothing it can scroll
   incrementally.
3. **Flet's default window is larger than this machine's 1280×720 screen**, and
   a scroller whose viewport is taller than the display believes its content
   fits — so it will not scroll to what you cannot see.

## 3. Functional Requirements

### 3.1 The list **is** the rows

```python
def build_grid_header(mode: GridMode) -> ft.Control
def build_grid_rows(page, db, mode, bus=None, search=None) -> list[ft.Control]
def build_grid_with_toggle(page, db, bus) -> ft.Control
```

An `ft.ListView(expand=True, ...)` whose **children are the row controls** —
not a DataTable inside a scroller. The header sits **outside** the list and
stays visible while the rows scroll under it.

The data source is unchanged: `generate_teacher_view` / `generate_class_view`
(FEAT-020), rendered fresh on every toggle, never cached (CLAUDE.md law 4.1).

### 3.2 One scroll axis, ever

Columns are **fixed-width with wrapping cell text**, sized so a whole row fits a
1280 px screen:

| | teacher mode | class mode |
|---|---|---|
| index | 36 | 36 |
| name | 150 | 70 |
| per period ×7 | 132 | 160 |
| total | 56 | — |
| **row width** | **1166** | **1226** |

An earlier attempt nested a horizontal scroller inside the vertical one, which
made things **worse** — two axes fighting is harder to use than one that clips.
Wrapping (max 3 lines, 11 px) is what buys the fit; a class-view cell can reach
62 characters.

### 3.3 The window is maximised at startup

`page.window.maximized = True` in `app.main` pins the window to the working
area, so the lists are bounded by something real (root cause 3). This is a
one-line shell change that belongs to this feature, not to FEAT-050.

### 3.4 Search — a route that does not depend on scrolling at all

A *"Find a teacher or class"* box filters the rows, plus a **"showing N of M"**
counter. This is the durable answer to "10-B is missing": typing `10-B` narrows
the list to it whatever the window height, on any screen, regardless of whether
scrolling behaves. `on_change` is correct here — the platform quirk is
`Dropdown`-specific (P8-OVERVIEW §5.1), and `TextField` genuinely has
`on_change`.

### 3.5 Sibling fixes made for the same latent reason

- `teacher_panel.py`'s fixed `height=220` list showed about 5 of 26 teachers;
  dropped in favour of the panel's own outer scroll (`expand` does not apply
  there — that list sits inside an already-scrolling `Column`).
- `builder.py` gained `scroll`.
- `solver_screen.py`'s **OR-Tools-unavailable** branch gained `scroll`: OR-Tools
  is optional (FEAT-070 §1.1), so that branch is a real shipping configuration,
  not a can't-happen fallback.

## 4. Acceptance Criteria

- [ ] The Grid's row container is a bounded scroller and its children are the
      individual rows — `test_grid_can_scroll_vertically`.
- [ ] A row's total fixed width fits the target screen —
      `test_grid_row_fits_the_screen_width`.
- [ ] A row is built for **every** teacher and **every** class-section, 10-B
      included — `test_grid_builds_a_row_for_every_teacher_and_class` (this
      proves the rows were always built and the defect was layout only).
- [ ] Typing a class name narrows the list to it —
      `test_grid_search_reaches_any_row_without_scrolling`.
- [ ] **The class of bug, not just this instance:** every tab body either
      scrolls at the top level or bounds a scroller with `expand=True` —
      `test_every_tab_can_reach_all_of_its_content`.

All were verified to fail against the old code first.

## 5. Manual QA — still owed by a human

**Interactive scrolling is not verified by the suite and is not claimed.**
Synthetic mouse-wheel and keyboard input do not reach the Flutter window on this
machine — a simulated click on the Grid tab did not even switch tabs, and
several intermediate conclusions drawn from those screenshots ("scrolling stops
at row 14") were measuring undelivered input, not the app (P8-OVERVIEW §6).

- [ ] Mouse wheel reaches teacher row 26 and class row 18 (10-B).
- [ ] The header stays visible while the rows scroll.
- [ ] No horizontal scrollbar appears at 1280 px width.
- [ ] The toggle switches modes without a flash of stale data.

## 6. Out-of-Scope

- **Virtualisation / lazy row building** — 26 and 18 rows; `ft.ListView` already
  handles this scale.
- **Editing from the grid** — the Grid stays read-only (FEAT-050 §2.2); cell
  editing is the Class Editor's job (FEAT-081), at the grain where a tukra is
  visible.
- **Column resizing or sorting** — not requested; fixed widths are what
  guarantee the single-axis property in §3.2.

## 7. Amendment to FEAT-050

`FEAT-050.md` §2.2's `build_grid(page, db, mode) -> ft.Control` rendering into an
**`ft.DataTable`** is **superseded** by §3.1 above. The column shape, the data
sources and the read-only stance are unchanged; only the widget and the sizing
strategy are. FEAT-050 §5's manual-QA line *"Grid scrolls/paginates sensibly for
all 27 teacher rows / 18 class-section rows"* was the right check and was never
run — §4 now automates the part that can be automated and §5 keeps the rest
explicitly outstanding.

## Cross-References

- **CLAUDE.md law 4.1** — rendered fresh, never a second copy of schedule state.
- **`docs/specs/FEAT-020.md`** — the view generators, reused unmodified.
- **`docs/specs/FEAT-050.md` §2.2, §5** — the contract this supersedes.
- **`docs/specs/P8-OVERVIEW.md` §5.3, §6** — the layout rules and the
  verification caveat.

---

**End of FEAT-087 Spec**
