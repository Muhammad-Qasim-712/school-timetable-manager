from timetable.views import ResolvedDayCell, compress_days


def test_compress_days_empty_input_returns_empty_string():
    assert compress_days([]) == ""


def test_compress_days_full_week_omits_suffix():
    cells = [
        ResolvedDayCell(day=d, teacher_id=5, teacher_short="Bilal", label="Comp")
        for d in range(1, 6)
    ]
    assert compress_days(cells) == "Comp/Bilal"


def test_compress_days_partial_days_appends_suffix():
    cells = [
        ResolvedDayCell(day=1, teacher_id=5, teacher_short="Bilal", label="Comp"),
        ResolvedDayCell(day=2, teacher_id=5, teacher_short="Bilal", label="Comp"),
    ]
    assert compress_days(cells) == "Comp/Bilal(1,2)"


def test_compress_days_single_day_no_trailing_comma():
    cells = [ResolvedDayCell(day=3, teacher_id=5, teacher_short="Bilal", label="Comp")]
    assert compress_days(cells) == "Comp/Bilal(3)"


def test_compress_days_tukra_split_matches_quoted_example():
    cells = [
        ResolvedDayCell(day=1, teacher_id=12, teacher_short="Irfan", label="Urdu"),
        ResolvedDayCell(day=2, teacher_id=12, teacher_short="Irfan", label="Urdu"),
        ResolvedDayCell(day=3, teacher_id=12, teacher_short="Irfan", label="PT"),
        ResolvedDayCell(day=4, teacher_id=12, teacher_short="Irfan", label="PT"),
        ResolvedDayCell(day=5, teacher_id=12, teacher_short="Irfan", label="PT"),
    ]
    assert compress_days(cells) == "Urdu/Irfan(1,2), PT/Irfan(3,4,5)"


def test_compress_days_split_regular_matches_quoted_example():
    cells = [
        ResolvedDayCell(day=1, teacher_id=8, teacher_short="Zulfiqar", label="P.St"),
        ResolvedDayCell(day=2, teacher_id=8, teacher_short="Zulfiqar", label="P.St"),
        ResolvedDayCell(day=3, teacher_id=8, teacher_short="Zulfiqar", label="P.St"),
        ResolvedDayCell(day=4, teacher_id=19, teacher_short="Haroon", label="TJQ"),
        ResolvedDayCell(day=5, teacher_id=19, teacher_short="Haroon", label="TJQ"),
    ]
    assert compress_days(cells) == "P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)"


def test_compress_days_noncontiguous_groups_ordered_by_first_appearance():
    cells = [
        ResolvedDayCell(day=1, teacher_id=1, teacher_short="A", label="X"),
        ResolvedDayCell(day=3, teacher_id=1, teacher_short="A", label="X"),
        ResolvedDayCell(day=2, teacher_id=2, teacher_short="B", label="Y"),
        ResolvedDayCell(day=4, teacher_id=2, teacher_short="B", label="Y"),
        ResolvedDayCell(day=5, teacher_id=2, teacher_short="B", label="Y"),
    ]
    assert compress_days(cells) == "X/A(1,3), Y/B(2,4,5)"


def test_compress_days_duplicate_day_row_deduped():
    cells = [
        ResolvedDayCell(day=1, teacher_id=5, teacher_short="Bilal", label="Comp"),
        ResolvedDayCell(day=1, teacher_id=5, teacher_short="Bilal", label="Comp"),
        ResolvedDayCell(day=2, teacher_id=5, teacher_short="Bilal", label="Comp"),
    ]
    assert compress_days(cells) == "Comp/Bilal(1,2)"


def test_compress_days_return_type_is_always_str():
    assert isinstance(compress_days([]), str)
    cells = [ResolvedDayCell(day=1, teacher_id=5, teacher_short="Bilal", label="Comp")]
    assert isinstance(compress_days(cells), str)
