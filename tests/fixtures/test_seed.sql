-- School Timetable Manager — Seed Data
-- Academic session: 2026-27
-- Invented test roster.

-- Schema version (for migration tracking; see P0 design)
PRAGMA user_version = 1;

-- ==============================================================================
-- Teachers (27 invented teachers; sentinel id=0 is inserted by init_db(), not here)
-- ==============================================================================
INSERT INTO teachers (id, full_name, short_name, designation, target_periods, active, left_date) VALUES
(1, 'Mr. Muhammad Bilal, C/Ins', 'Bilal', 'CST', 27, 1, NULL),
(2, 'Ms. Maryam Khan', 'Maryam', 'TGT', 27, 1, NULL),
(3, 'Mr. Umair Ahmed', 'Umair', 'TGT', 27, 1, NULL),
(4, 'Mr. Zulfiqar Hussein', 'Zulfiqar', 'TGT', 27, 1, NULL),
(5, 'Mr. Haroon Ali', 'Haroon', 'TGT', 27, 1, NULL),
(6, 'Mrs. Farida Malik', 'Farida', 'TGT', 27, 1, NULL),
(7, 'Mr. Hassan Raza', 'Hassan', 'TGT', 27, 1, NULL),
(8, 'Ms. Irfan Begum', 'Irfan', 'TGT', 26, 1, NULL),
(9, 'Mr. Waleed Maqsood', 'WaleedM', 'TGT', 25, 1, NULL),
(10, 'Mr. Waleed Zahid', 'WaleedZ', 'SST', 25, 1, NULL),
(11, 'Mr. Asif Iqbal', 'Asif', 'CST', 24, 1, NULL),
(12, 'Ms. Sadia Majeed', 'Sadia', 'CST', 24, 1, NULL),
(13, 'Mr. Imran Khan', 'Imran', 'PET', 22, 1, NULL),
(14, 'Mr. Saeed Ahmad', 'Saeed', 'PET', 21, 1, NULL),
(15, 'Mr. Nadir Khan', 'Nadir', 'Lab Asst', 20, 1, NULL),
(16, 'Mr. Rashid Ali', 'Rashid', 'Lab Asst', 19, 1, NULL),
(17, 'Ms. Hina Malik', 'Hina', 'Librarian', 18, 1, NULL),
(18, 'Mr. Fahad Mahmood', 'Fahad', 'Intern', 15, 1, NULL),
(19, 'Mr. Arif Waqar', 'Arif', 'Intern', 14, 1, NULL),
(20, 'Mrs. Rabia Khan', 'Rabia', 'TGT', 27, 1, NULL),
(21, 'Mr. Sohail Ahmed', 'Sohail', 'TGT', 26, 1, NULL),
(22, 'Ms. Zainab Ali', 'Zainab', 'TGT', 25, 1, NULL),
(23, 'Mr. Karim Hassan', 'Karim', 'CST', 24, 1, NULL),
(24, 'Ms. Nida Malik', 'Nida', 'CST', 23, 1, NULL),
(25, 'Mr. Shabir Ahmad', 'Shabir', 'PET', 20, 1, NULL),
(26, 'Mr. Ali Raza', 'Ali', 'Lab Asst', 18, 1, NULL),
(27, 'Dr. Ayub Khan', 'Ayub', 'VP', 10, 1, NULL);

-- ==============================================================================
-- Subjects (16; Library explicitly excluded per requirement 14)
-- ==============================================================================
INSERT INTO subjects (id, canonical_name, short_form) VALUES
(1, 'English', 'Eng'),
(2, 'Urdu', 'Urdu'),
(3, 'Maths', 'Math'),
(4, 'General Science', 'G.Sc'),
(5, 'Physics', 'Phys'),
(6, 'Chemistry', 'Chem'),
(7, 'Biology', 'BIO'),
(8, 'Computer', 'Comp'),
(9, 'Islamiat', 'Isl'),
(10, 'Social Studies', 'S.St'),
(11, 'Pakistan Studies', 'P.St'),
(12, 'Nazra', 'Nazra'),
(13, 'TJQ (Tarjum-tul-Quran)', 'TJQ'),
(14, 'Tables (Maths)', 'Tables'),
(15, 'PT (Physical Training)', 'PT'),
(16, 'General Knowledge', 'GK');

-- ==============================================================================
-- Class Sections (18 total: grades 1–10, structured with capacity + extras per grade)
-- ==============================================================================
-- Grades 6–10: 2 sections each, capacity=7, extras=0 (10 sections)
-- Grades 4–5: 2 sections each, capacity=6, extras=1 (4 sections)
-- Grades 1–3: 4 sections (1, 2-A, 2-B, 3), capacity=5, extras=2 (4 sections)
INSERT INTO class_sections (id, name, grade, section, capacity, extras) VALUES
-- Grades 6–10 (10 sections)
(1, '6-A', '6', 'A', 7, 0),
(2, '6-B', '6', 'B', 7, 0),
(3, '7-A', '7', 'A', 7, 0),
(4, '7-B', '7', 'B', 7, 0),
(5, '8-A', '8', 'A', 7, 0),
(6, '8-B', '8', 'B', 7, 0),
(7, '9-A', '9', 'A', 7, 0),
(8, '9-B', '9', 'B', 7, 0),
(9, '10-A', '10', 'A', 7, 0),
(10, '10-B', '10', 'B', 7, 0),
-- Grades 4–5 (4 sections)
(11, '4-A', '4', 'A', 6, 1),
(12, '4-B', '4', 'B', 6, 1),
(13, '5-A', '5', 'A', 6, 1),
(14, '5-B', '5', 'B', 6, 1),
-- Grades 1–3 (4 sections: single sections for 1, 3; two sections for 2)
(15, '1', '1', NULL, 5, 2),
(16, '2-A', '2', 'A', 5, 2),
(17, '2-B', '2', 'B', 5, 2),
(18, '3', '3', NULL, 5, 2);

-- ==============================================================================
-- Dependent tables seeded as EMPTY (to be populated by P5 UI)
-- ==============================================================================
-- class_masters: will be populated when class masters are assigned (P5)
-- elective_blocks: will be populated when elective blocks are configured (P5)
-- assignments: will be populated by the builder (P5)

-- ==============================================================================
-- Verification (run after seed load; see P0_data_foundation.md)
-- ==============================================================================
-- Expected totals (never hard-coded; always derived from class_sections):
-- - Teachers: 28 (27 + sentinel id=0)
-- - Subjects: 16 (Library excluded)
-- - Class-sections: 18
-- - Total capacity: 10×7 + 4×6 + 4×5 = 70+24+20 = 114/day → 570/week (regular)
-- - Total extras: 4×1 + 4×2 = 4+8 = 12/day → 60/week (tukra)
-- - Grand total: 630/week
