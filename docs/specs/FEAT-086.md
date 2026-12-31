# FEAT-086 — Status bar: the headline counts only work that is actually done

**Phase:** P8 (audit remediation, post-delivery)
**Feature:** FEAT-086 (`views.StatusSummary` extension, `app.build_status_bar`)
**Upstream deps:** FEAT-050 §2.3 (`compute_status_summary`), which this amends;
FEAT-084 (the screen that resolves what the new numbers report).
**Downstream gates:** none.

---

## 1. Goal

Reported by the user: the bar read

```
630/630 assigned · 19 open · 0 clashes
```

and was called an impossibility. **Both numbers were correct; the headline was
not.** They count different things:

- `assigned_count` — cells that have a row. An **orphaned** row (teacher_id = 0)
  still occupies its cell, so it counts as assigned.
- `open_count` — work outstanding: empty cells **plus** rows whose teacher is
  the Unassigned sentinel.

Because a departing teacher's slots are orphaned rather than deleted
(CLAUDE.md §7), a timetable can legitimately have all 630 cells filled while
some still need a teacher. The model was right — and
`test_compute_status_summary_orphan_counted_as_open_not_unassigned` pins that
deliberately, so it was left alone.

**A first attempt only fixed the wording**, still leading with `assigned_count`,
so it read `630/630 filled · 19 need a teacher`. The user rejected that, and
rightly: a headline that counts a period nobody teaches **overstates readiness**,
which is precisely the false-completion signal this whole phase exists to
correct. The objection was the substance, not the phrasing.

## 2. Functional Requirements

### 2.1 `StatusSummary` splits the total three ways

```python
@dataclass
class StatusSummary:
    total_expected: int
    assigned_count: int          # conservation measure — the cell has a row
    open_count: int
    clash_count: int
    empty_count: int = 0         # no row at all
    unstaffed_count: int = 0     # a row, but its teacher is the sentinel
    staffed_count: int = 0       # genuinely finished — filled AND staffed
```

**The three always sum to the total:**

```
staffed_count + empty_count + unstaffed_count == total_expected
```

### 2.2 It is a subtraction, never a stored number

```python
staffed_count = total_expected - unassigned_count - open_slot_count
```

Nothing about "19" or "630" is written anywhere:

- `total_expected` is `SUM(capacity + extras) * 5` over `class_sections` —
  derived, never hard-coded (CLAUDE.md law 5). Add or drop a class-section and
  it moves on its own.
- the two deductions come from `run_all_validations(db)` on **every refresh**,
  counting whatever is actually wrong right now.

So the rule is *"always subtract everything still outstanding from the total"*,
and it holds for any teacher, any number of departures, any roster. Delete a
second teacher tomorrow and the headline drops without anyone touching the code;
staff those periods and it climbs back.

### 2.3 `assigned_count` keeps its original meaning

It remains the **conservation** measure — "the cell is occupied, so nothing was
lost" (CLAUDE.md §7: a departing teacher's slots are orphaned, never deleted).
That is a different and still-useful question, and every FEAT-050 acceptance
criterion about it still holds unchanged. It simply is not what the headline
should lead with.

### 2.4 The rendered bar

Only the numbers that apply are shown, each named for what it is:

```
630/630 filled · 0 clashes                              <- complete, green
611/630 filled · 19 need a teacher · 0 clashes          <- 19 orphaned
606/630 filled · 5 empty · 19 need a teacher · 0 clashes
```

Singular/plural is handled ("1 needs a teacher").

**Green is reserved for genuinely complete:**

```python
complete = summary.staffed_count == summary.total_expected and not summary.clash_count
```

Previously the guard was `assigned == total`, so the app **would have shown a
green "all done" while 19 periods had no teacher.** Red still wins on any clash.

### 2.5 Where the user goes next

"N need a teacher" is only honest if there is somewhere to resolve them: the
**Open Slots** tab (FEAT-084) lists every one with its own teacher picker.

## 3. Acceptance Criteria

- [ ] Orphan one cell in the golden fixture: `assigned_count == 630` (the cell
      still has a row) **and** `staffed_count == 629` —
      `test_compute_status_summary_staffed_excludes_orphans`. Pins that the two
      measure different things on purpose.
- [ ] **Generality, so it cannot be a fix that only works for 19:**
      `test_staffed_count_always_equals_total_minus_outstanding` runs
      (orphans, holes) = (1,0), (7,0), (40,0), (5,3), (0,11) and asserts
      `staffed + empty + unstaffed == total_expected` every time, restoring the
      fixture between runs. A hard-coded fix that happened to produce 611 cannot
      pass this.
- [ ] The headline **number itself** is strictly below the total whenever
      anything is outstanding — `test_status_bar_never_claims_complete_while_work_is_outstanding`.
      The assertion is on the number, not on the wording, because the number is
      what was objected to.
- [ ] Every existing FEAT-050 §4 criterion still passes unchanged.
- [ ] Observed live: `data/timetable.db` → `630/630 filled · 0 clashes`;
      the packaged DB with 19 orphans → `611/630 filled · 19 need a teacher ·
      0 clashes`; orphan counts 0/1/5/25/100 → 630, 629, 625, 605, 530.

## 4. Out-of-Scope

- **Redefining `assigned_count`** — considered and rejected in §2.3; it is the
  conservation measure and three FEAT-050 tests pin it.
- **Showing every violation kind in the bar** — FEAT-050 §2.3's deliberate
  narrowness stands; the detailed breakdown is the validation panel's job
  (FEAT-052).
- **Making the numbers clickable** — the Open Slots tab is a tab; a click target
  on the bar was never built and is not required by SPEC.md §7's description.

## 5. Amendment to FEAT-050

`FEAT-050.md` §2.3's `StatusSummary` (four fields) and its rendered headline are
**extended, not replaced**, by this spec. Where FEAT-050 says the bar reads
`"X/630 assigned · N open · M clashes"`, the shipped bar reads as §2.4 above.

## Cross-References

- **CLAUDE.md law 5** — never hard-code 630; the reason `total_expected` and
  therefore `staffed_count` are both derived.
- **CLAUDE.md §7** — orphaned, never deleted; the reason all three counters are
  needed rather than one.
- **`docs/specs/FEAT-050.md` §2.3, §4** — the contract this amends.
- **`docs/specs/FEAT-084.md`** — where the reported work gets resolved.
- **`PROGRESS.MD`, "status bar read 630/630 assigned · 19 open"** — the record,
  including the rejected first attempt.

---

**End of FEAT-086 Spec**
