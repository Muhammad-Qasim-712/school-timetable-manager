# FEAT-102 — Period 1 and the 9th/10th Comp/Bio pair are locked; the pair reads as one slot

## 1. Why

The user reported two problems on 2026-10-08:

1. **Plans moved what must not move.** Change plans often moved period 1 or
   the 9th/10th Computer/Biology period. Period 1 is always the class
   teacher's. The Comp/Bio period splits each section in half: half goes to
   the lab for Computer and half stays for Biology. A split class cannot
   trade places with a subject taught to the whole section. Picking such a
   plan produced a real clash. *"If a plan includes such change discard that
   plan at all, don't put it in front of user."*
2. **The pair was shown as two subjects.** 9-A showed Computer and 9-B
   showed Biology. In reality both sections have both at that period.

## 2. Root cause

The locks already existed, but they depended on data the live timetable
doesn't have:

- The resolver, `is_cell_protected` and the solver's auto-resolve all locked
  period 1 only **when a `class_masters` row existed**. The live database
  has none.
- They locked `elective_block` rows, but the live 9th/10th Comp/Bio was
  entered as plain `single` rows: 9A P5 Comp/Bilal, 9B P5 Bio/Sadia,
  10A P2 Comp/Bilal and 10B P2 Bio/Maryam. The live database has no
  `elective_blocks`.

## 3. Rules

- **Period 1 is locked in every class**, with or without a `class_masters`
  row (`resolver._is_locked`, `is_cell_protected`, `auto_resolve_move`).
- **An elective block is locked.** Elective blocks exist only for the
  two-section grades 9 and 10, so Computer in grades 6–8 stays movable.
- **Safety net:** `find_resolution_plans` and `find_staffing_plans` discard
  any candidate plan with a step that touches a locked column or goes from
  or to period 1 (`_touches_lock`). The search already avoids these; the
  net makes the guarantee independent of the search.
- **Exact wording:** `lock_reason()` tells the user exactly why. The Grid's
  drag-and-drop and the whole-week move dialog say it *before* searching,
  and the move dialog no longer offers a locked period as a target.
- **Period 1 is changed by hand only.** The Class Editor's "Change class
  teacher…" offers teachers free at period 1 on all five days, previews,
  and calls `set_class_teacher`. That updates all five rows and any
  `class_masters` row; the subject is unchanged. "Move to another slot" is
  not offered on period 1.

## 4. Pairing (`operations.py`, `db.py`)

- `find_unpaired_comp_bio` finds a grade 9/10 period where one section has
  Computer and the other Biology, both ordinary rows, each taught by one
  teacher on all five days.
- `pair_comp_bio` creates one `elective_blocks` row per day (the FEAT-054
  model) and re-points the two existing rows at it. Same teachers,
  subjects, rooms and row count, so conservation cannot move. It is one
  history entry per pairing, named for its class and period.
  `preview_pair_comp_bio` shows the result first.
- `pair_all_comp_bio_once` runs on app start, **once**. It records
  `feat102_pair_comp_bio` in `app_migrations` so an undone pairing is not
  silently redone. Later cases use the Class Editor's "Pair as Comp/Bio".
- **Undo now covers `elective_blocks`.** The `action_block_step` journal and
  its insert/update triggers (`ensure_block_log`) let
  `rollback_last_action` delete blocks created by an action and restore
  blocks it changed. Before this, undoing `create_elective_block` left an
  orphan block, and undoing `move_block` left the block at its new period.

## 5. Display

- **Class view:** a week of per-day blocks compresses to one fragment,
  `Comp/Bilal, BIO/Sadia`, in **both** sections (`(1,2)` only for a
  partial week).
- **Teacher view and detailed teacher export:** an elective row names
  both sections (`Comp/9A,9B`). Totals still count rows, so workload is
  unchanged.
- **Class Editor:** both sections' cells show the pair. Clicking one
  explains it and offers no single-cell action.

## 6. Measured on the live timetable (in-memory copy, 2026-10-08)

Pairing found both grades (9 P5, 10 P2) and created 10 blocks, with 0
violations. Of the 620 possible move requests, 461 plans were offered and
none touches period 1 or the pair. 22 columns are locked (18 period 1 +
4 Comp/Bio).
