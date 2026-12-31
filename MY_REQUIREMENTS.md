# School Timetable App — My Requirements

*This document contains my own specifications, corrected for language and arranged in a logical sequence. Nothing has been added to or removed from my original intent. A separate section at the end lists what was assumed/derived from my actual timetable files.*

---

## A. The problem and what I want to automate

In school I have to manage the school timetable: creating the school timetable, and frequently changing teacher subjects, a teacher's specific periods, the overall number of periods per teacher, and clash management — the same period should not be assigned to two teachers, and a period should not be left vacant.

When the timetable is created teacher-wise (teachers in columns and periods in rows), we immediately have to convert it to class-wise. Currently we do this work in Google Sheets. When we make changes in the teacher-wise timetable, we have to make the changes in the class-wise timetable as well, and mostly we cannot maintain consistency between both.

Now I want to automate this responsibility. I want to know the best strategy for this: whether sole software with database management can solve it, or whether we should include AI agents with databases, or Claude Code skills with Google Sheets.

## B. Choosing the solution

Google Sheets + Apps Script is a new concept for me. Will it solve 100% of my problem — is it the best of all solutions, or are you suggesting it only because it is easy? I want to build the best solution, which should be simple enough to run on my PC and give me 100%. I will build this with the help of Claude Code in a few days.

I want another option instead of Streamlit. I want to run the app in one or very few clicks; it should have a good interface, and be easy to open frequently without dependencies.

**Who will use it:** Only me, on only my PC.

---

## C. Core functional requirements

### 1. Alternative subjects — Computer / Biology elective block

There is another requirement which is very necessary in our school's case. In classes 9th and 10th, some students choose Computer and some choose Biology; both are alternative subjects, and adjusting their periods is also a difficulty.

Biology and Computer of both sections of 9th and 10th are placed in a single period: Computer students move into one section and Biology students move into the second classroom. So for both sections, the Computer and Biology period is adjusted in the same period slot — for both of 9th's two sections and for both of 10th's sections.

We have to change the period of the Computer teacher of 9th and 10th, and we also have to move the Biology teacher's period as well. I want this feature to be prominent in the project.

### 2. The four timetable formats to share

I have to immediately WhatsApp or email four formats of the timetable:

1. Concise teacher-wise — a one-pager with one row for one teacher.
2. Concise class-wise — a one-pager with one row for one class-section.
3. Teacher-wise detailed — one class in the heading, columns are all working days, rows are all periods from 1 to 7.
4. Teacher-wise detailed — with the teacher's name in the heading; the table contains that teacher's timetable, with days in the first column and periods on the top row.

*(Clarifications I confirmed: Format 2 = one row per class-section (9-A, 9-B…). Format 4 = one separate table per teacher, teacher's name in the heading, containing that teacher's weekday timetable.)*

The app should immediately and consistently maintain these four types of timetable, and all should be ready to share, or at least downloadable, for manual sharing.

I need all four formats to be downloadable in **PDF and CSV** as well (in addition to Excel).

### 3. First stage — build a new timetable, with class-master constraint

In the first stage, build a new timetable in which we select a teacher from a dropdown, then select 5 or 6 compulsory subjects along with classes (like Islamiat 6th-A).

Some teachers are class masters of some class, so it is a constraint for them that the first period of that class must be allotted to that teacher, and the class master will teach his allocated subject for that class.

**Class-master lock:** the reserved first period applies to all 5 days (Monday–Friday), period 1.

### 4. Change a teacher's subject with clash checking

Sometimes we have to change the subjects of teachers very frequently. When we change the subjects of a teacher, some clashes appear in the timetable. Our proposed software must give the facility to change a teacher's subject while creating [detecting] clashes, and give a short mechanism to check if there is any clash or conflict.

### 5. Change a teacher's period — chain-of-clashes resolution

Many times we have to change the period of a teacher. When we change the period of a teacher (e.g. shifting the 8th period of 4th-B Islamiat to the 3rd period), a definite clash or conflict appears, because where we shift it, another teacher is already allotted a subject. We move that other teacher's period to the vacant one, and there another clash appears — so a chain of clashes erupts until full resolution.

Our proposed timetable app must consider this. It must give an option to shift one period to another position while resolving the conflict, and the whole set of changes it has to make should be highlighted or marked.

**Resolution mode:** both — guided manual resolution first, and an automatic resolver later.

---

## D. Extra periods ("tukry") and subject naming

### 6. Fixed period capacities and extra periods

There is one more very important constraint to consider. The school has 7 periods. Higher classes — 6th, 7th, 8th, 9th and 10th — have exactly 7 subjects, so they don't have extra periods. But classes 5th and 4th have 6 subjects, so they have one extra period. Classes 1, 2 and 3 have 5 subjects, so they have two extra periods.

**Capacities are fixed by grade:** 6th–10th = 7, 4th–5th = 6 + 1 extra, 1st–3rd = 5 + 2 extras.

### 7. Nature of extra periods (tukry)

These extra periods are not allotted to one teacher for the whole week; they are used to adjust the number of a teacher's periods per week.

The name of these periods is changed according to the situation — for example, the extra period's subject name is "Writing Skill", sometimes they are called "Maths Tables". So these periods are broken down, as they are not allotted as a whole-week assignment to a single teacher; that is why in our local language we sometimes call them *tukry* (parts). Their subject names are also changed and are not taken from the regular subjects in the subjects table. So the software should treat them differently and provide the facility to change the subject name at any time.

### 8. Extra periods can re-teach a regular subject

In these extra periods, some important subject is re-taught. For example, if the 1st period was English (an important subject) and the 6th period is extra, then there is a sure option that the 6th period will also be dedicated to English. This means the names of extra periods may come from the regular subject name of that specific class.

### 9. Day-numbering in extra periods (the (1,2) notation)

When we allot an extra period (tukra) to a teacher, some numbers in parentheses are written which show on which days the teacher will attend that period. For example, in "Urdu/Irfan(1,2), PT/Irfan(3,4,5)", counting from 1 to 5 means all five weekdays — 1 for Monday, 2 for Tuesday, etc. So "1,2" means Irfan will teach Urdu on Monday and Tuesday only (note the Urdu name came from a regular subject name).

### 10. Short forms for all subjects

All subjects — whether regular or broken-down (tukry) — must have a short form, because a short form takes less space in the timetable on paper.

**Short form for tukry:** auto-suggested, and I can edit it.

---

## E. Teachers joining and leaving

### 11. Add and remove teachers

A teacher can leave the school with or without a replacement, and another teacher can join the school — either as an addition to the teacher pool or as a replacement for someone. In either case, some subjects are taken from a teacher and allotted to another one, whether new or old.

The software must give the opportunity to add and remove teachers. When a teacher is removed, all of their assignments should become open, to give to any other teacher. When a new teacher comes, free assignments could be allotted to him.

**Departure record:** ask me each time — some teachers may come back some time, some may not.
**Replacement handover:** both options available — one-click bulk handover, and slot-by-slot reassignment.

---

## F. The 630-slot master rule

### 12a. Split regular subject across the week (two teachers sharing one regular slot)

One requirement was overlooked before but is very important. Looking at the actual timetable: for class 10th's both sections, "P.St / Zulfiqar (1,2,3), TJQ / Haroon (4,5)" — that is, Pakistan Studies (P.St) and Tarjum-tul-Quran (TJQ) collectively equal one single full-week regular subject. For the first three days Pakistan Studies is taught, and for the remaining two days TJQ is taught. So consider this also a broken setup — 3 days one subject, 2 days a second subject — which as a whole equals one full subject of 5 days. The teachers are different for both TJQ and P.St.

**Rule:** the day-parts of such a split-regular slot must always fully cover all 5 days, with no gap and no overlap.

### 13. Conservation of 630 assignments

There are 18 classes (as seen in the timetable), 7 periods per day, 5 days per week. Multiplying them gives 630 assignments per week, which must be allotted among the teachers.

Our app must maintain and preserve these 630 must-be-assigned periods. The software should ensure that among the 630 there is no assignment that is unassigned or assigned to two persons.

A slot that is split between two subjects/teachers across the week (as in requirement 12a — e.g. P.St/Zulfiqar on days 1–3 and TJQ/Haroon on days 4–5 for 10th's both sections) still counts as **one** filled regular slot per day toward the 630, not two. It is one weekly period shared by day, not an extra period. So the split does not change the 630 total: each of the 5 days of that slot is covered exactly once (by whichever of the two teachers is scheduled that day), which is exactly what the conservation rule requires — no unassigned day, no day given to two persons.

If we select a teacher from the dropdown, only the unassigned slots among the 630 should appear. And for ease, there should be a search mechanism during selection to reach the exact slot easily.

This 630 figure also matches the subject counts: 10 classes have 7 subjects, 4 classes have 6 subjects, and 4 classes have 5 subjects — together they count 114, multiplied by 5 becomes 570. 4 classes have 1 extra each, and 4 classes have 2 extras each, so the total is 12, and multiplying by 5 days becomes 60; 60 + 570 is 630. The software development should look at this for cross-checking and conflict management. (Note: a split-regular slot like P.St+TJQ is counted within the 570 regular total as a single weekly slot — the P.St days and the TJQ days are two halves of one slot, not two separate slots.)

### 14. Library is not a subject

Library is not a subject; it is not included in the 630 total sum. It was just a space-filler for the librarian, to show the higher-ups that the librarian sits in the library during his vacant periods.

---

## G. Deliverable

I want the correct, logically sequenced, rewritten version of my prompts in one file — rectified and arranged, without omitting or adding anything, so that I can check whether these specifications are fulfilled or not. What was assumed from the actual timetable files should be written separately at the end of my requirements.

---
---

# Appendix: Assumptions Derived from the Actual Timetable Files

*The following details were NOT stated explicitly in my prompts above. They were read/inferred from my uploaded timetable PDFs (teacher-wise concise, teacher-wise detailed, class-wise concise) to build the data model and seed data. Listed separately so I can verify them.*

### On school structure
- **18 class-sections identified as:** 10-A, 10-B, 9-A, 9-B, 8-A, 8-B, 7-A, 7-B, 6-A, 6-B (grades 6–10, two sections each); 5-A, 5-B, 4-A, 4-B (grades 4–5, two sections each); and 1, 2-A, 2-B, 3 (grade 2 has two sections; grades 1 and 3 are single) — *this last point (1, 2A, 2B, 3) was confirmed by me.*
- Working days assumed Monday–Friday (5 days); periods numbered I–VII (1–7).

### On teachers
- **27 teachers** extracted, with full names, and **short names** taken from the abbreviations used in the class-wise sheet (e.g. Bilal, Maryam, Umair; WaleedM for Waleed Maqsood vs WaleedZ for Waleed Zahid).
- Each teacher's **weekly period target** taken from the "Total Ps" column of the teacher-wise sheet (ranging from 10 for the VP, ~20–24 for library/lab/PTI staff, to 25–27 for teaching staff) — i.e. the target is per-teacher, not a global 25.
- Non-teaching/support roles (VP, Librarian, Lab Assistant, Lab Attendant, H/T, PTIs, Interns) still carry timetabled periods.

### On subjects
- **16 canonical subjects** identified: English, Urdu, Maths, General Science, Chemistry, Physics, Biology, Computer, Islamiat, Social Studies, Pakistan Studies, Nazra, TJQ, Tables, PT, General Knowledge.
- Source spelling variants were unified (e.g. G.Sc / GSC / G. Sc → "General Science"; Comp / Com / COM → "Computer"; Urdu / URDU → "Urdu"; MATHS / Math / MATH → "Maths").
- Short forms assigned for each (e.g. General Science → "G.Sc", Pakistan Studies → "P.St", Islamiat → "Isl").
- "Library" was treated as a subject at first, then removed per my clarification (it is not part of the 630).

### On the elective (Computer/Biology) blocks
- From the sheets: for **9-A & 9-B**, the shared elective slot is Computer = Bilal, Biology = Sadia.
- For **10-A & 10-B**, the shared elective slot is Computer = Bilal, Biology = Maryam.
- The exact day/period of each shared slot was left to be set when entering assignments.
- "AB" combined teaching (e.g. Comp 10AB, BIO 9AB) was read as one teacher teaching both sections together in that slot.

### On the (1,2,3)/(4,5) day-split notation
- Interpreted as weekday numbers, day 1 = Monday … day 5 = Friday — *confirmed by me.*
- Observed to apply to both regular periods (e.g. "P.ST 10A (1,2,3), ENG 2B(4,5)") and extra periods; both are stored per-day and compressed back to this notation on display.
- Also observed a **split regular subject across two teachers** in one slot (P.St/Zulfiqar + TJQ/Haroon for class 10) — this is the case I raised in requirement 12a; the 5-day-partition rule (no gap/overlap) was confirmed by me.

### On class masters
- No specific class-master → teacher/subject assignments were determinable from the files; left as a template to be filled in.

### On the 630 conservation figure
- Verified arithmetically from the above structure: (10×7)+(4×6)+(4×5) = 114 regular/day → 570/week; (4×1)+(4×2) = 12 extras/day → 60/week; total 630/week, which also equals 18 sections × 7 periods × 5 days.
