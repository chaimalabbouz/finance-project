"""Règles du découpage, sur de petits documents écrits à la main."""
from app.rag.chunking import ChunkingSettings, DocumentInput, FilingInfo, chunk_document, lost_numbers

FILING = FilingInfo("f", "r", "0000320193-23-000106", "0000320193", "Apple Inc.", "AAPL", "10-K", 2023, "FY", "2023-11-03", "2023-09-30")


def block(text="", section="Item 1. Business", kind="paragraph", **extra):
    return {"type": kind, "text": text, "section": section, "xpath": "/html/body/div", "table_id": None, **extra}


def cell(row, col, text, **extra):
    return {"row": row, "col": col, "text": text, "covered": False, **extra}


def table(rows, headers=(0,), **extra):
    grid = [[cell(i, j, text) for j, text in enumerate(row)] for i, row in enumerate(rows)]
    width = max(len(row) for row in rows)
    paths = [[rows[h][j] for h in headers if j < len(rows[h]) and rows[h][j]] for j in range(width)]
    return {"table_id": "t", "title": "Net sales", "section": "Item 1. Business", "classification": "data", "unit_hint": "USD",
            "scale_hint": 10**6, "header_rows": list(headers), "header_paths": paths, "warnings": [], "rows": grid, **extra}


def run(blocks, tables=None, images=(), **settings):
    document = DocumentInput("d", "https://www.sec.gov/x.htm", "x.htm", "primary", blocks, {"t": tables} if tables else {}, list(images))
    return chunk_document(FILING, document, ChunkingSettings(**settings))


def test_sections_are_never_mixed():
    result = run([block("Phones are sold worldwide. " * 5), block("Demand may fall. " * 6, section="Item 1A. Risk Factors")])
    assert [chunk.section for chunk in result.chunks] == ["Item 1. Business", "Item 1A. Risk Factors"]
    assert result.chunks[1].context == "Apple (AAPL) | 10-K | 2023 FY | Item 1A. Risk Factors"


def test_text_is_split_below_the_limit_without_loss():
    text = " ".join(f"Sentence number {i} explains one fact." for i in range(300))
    result = run([block(text)])
    assert len(result.chunks) > 1
    assert all(len(chunk.content) <= 1800 for chunk in result.chunks)
    assert " ".join(chunk.content for chunk in result.chunks) == text


def test_subheading_stays_with_its_text():
    result = run([block("A" * 900 + "."), block("Supply chain"), block("B" * 900 + ".")], text_max=1000)
    assert [chunk.content.split("\n")[0][:12] for chunk in result.chunks] == ["A" * 12, "Supply chain"]


def test_page_noise_is_removed():
    blocks = []
    for page in range(1, 6):
        blocks += [block(f"Useful paragraph {page} " + "about products. " * 5), block(str(page)), block("Apple Inc. | 2023 Form 10-K")]
    result = run(blocks)
    text = "\n".join(chunk.content for chunk in result.chunks)
    assert "Form 10-K" not in text and "\n3\n" not in text and "Useful paragraph 5" in text


def test_bullet_joins_its_text():
    result = run([block("The main risks are the following ones for the company:"), block("•"), block("Suppliers may stop their deliveries.")])
    assert "• Suppliers may stop" in result.chunks[0].content


def test_table_keeps_title_scale_and_joined_amounts():
    result = run([block("", kind="table", table_id="t")],
                 table([["", "2023", "2023", "2022", "2022"], ["iPhone", "$", "200,583", "$", "205,489"], ["Change", "(2", ")%", "7", "%"]]))
    assert result.chunks[0].content.split("\n") == [
        "Net sales", "Amounts in millions of USD", "Columns: – | 2023 | 2022", "iPhone | $200,583 | $205,489", "Change | (2)% | 7%"]
    assert result.chunks[0].metadata["scale"] == 10**6


def test_long_table_repeats_title_and_columns():
    rows = [["", "2023"]] + [[f"Product line {i}", f"{i},000"] for i in range(200)]
    result = run([block("", kind="table", table_id="t")], table(rows), table_max=900)
    assert len(result.chunks) > 3
    assert all(chunk.content.startswith("Net sales\nAmounts in millions of USD\nColumns: – | 2023\n") for chunk in result.chunks)
    assert all(len(chunk.content) <= 900 for chunk in result.chunks)
    assert sum(chunk.content.count("Product line") for chunk in result.chunks) == 200


def test_second_header_inside_a_table_is_kept():
    """Sans cela, les montants de 2022 seraient lus comme ceux de 2023."""
    rows = [["", "2023"]] + [[f"Line {i}", f"{i},111"] for i in range(30)] + [["", "2022"]] + [[f"Line {i}", f"{i},222"] for i in range(30)]
    result = run([block("", kind="table", table_id="t")], table(rows, headers=(0, 31)), table_max=300)
    for chunk in result.chunks:
        before, _, after = chunk.content.partition("Columns: – | 2022")
        assert ",222" not in before and ",111" not in after


def test_footnotes_stay_with_their_table():
    result = run([block("", kind="table", table_id="t"), block("(a) Includes services."), block("7"), block("", kind="table", table_id="t"),
                  block("(a) Excludes services.")], table([["", "2023"], ["iPhone", "200,583"]]))
    assert ["Includes" in chunk.content for chunk in result.chunks] == [True, False]
    assert "Excludes" in result.chunks[1].content


def test_table_of_contents_is_removed_but_not_a_data_table():
    toc = table([["Item 1.", "Business", "3"], ["Item 1A.", "Risk Factors", "9"], ["Item 2.", "Properties", "20"], ["Item 3.", "Legal", "21"],
                 ["Item 5.", "Market", "24"]], headers=())
    assert run([block("", kind="table", table_id="t")], toc).excluded[0].reason == "sommaire"
    stores = table([["", "2023"], *[[f"State {i}", str(i * 5)] for i in range(1, 9)]])
    assert len(run([block("", kind="table", table_id="t")], stores).chunks) == 1


def test_missing_scale_is_flagged():
    data = table([["", "2023"], ["iPhone", "200,583"]], scale_hint=None, warnings=["montants sans échelle écrite"])
    chunk = run([block("", kind="table", table_id="t")], data).chunks[0]
    assert chunk.metadata["scale_missing"] and "Scale of amounts not stated" in chunk.content


def test_only_useful_images_are_kept():
    images = [{"image_id": "1", "description": "Bar chart of revenue", "ocr": None}, {"image_id": "2", "description": None, "ocr": "x 1", "src": "logo.jpg"}]
    result = run([], images=images)
    assert [chunk.kind for chunk in result.chunks] == ["image"] and len(result.excluded) == 1


def test_ids_are_stable_and_unique():
    blocks = [block("Same text about products. " * 4), block("Same text about products. " * 4, section="Item 2. Properties")]
    first, second = run(blocks).chunks, run(blocks).chunks
    assert [chunk.id for chunk in first] == [chunk.id for chunk in second]
    assert len({chunk.id for chunk in first}) == 2


def test_changing_a_rule_keeps_the_id_of_identical_chunks():
    extra = [block("New paragraph about services. " * 4, section="Item 0. Cover")]
    text = [block("Same text about products. " * 4)]
    assert run(text).chunks[0].id == run(extra + text, min_chars=50).chunks[1].id


def test_cover_formulas_are_removed():
    result = run([block("Indicate by check mark whether the registrant is a shell company (as defined in Rule 12b-2). Yes ☐ No ☒")])
    assert not result.chunks and result.excluded[0].reason == "formule de la page de garde"


def table_run(rows, before=(), **extra):
    return run([*before, block("", kind="table", table_id="t")], table(rows, **extra))


def test_numbered_page_footer_is_removed():
    blocks = []
    for page in range(18, 23):
        blocks += [block(f"Useful paragraph {page} " + "about products. " * 5), block(f"Apple Inc. | 2025 Form 10-K | {page}")]
    text = "\n".join(chunk.content for chunk in run(blocks).chunks)
    assert "Form 10-K" not in text and "Useful paragraph 22" in text


def test_numbered_lines_that_are_not_footers_stay():
    blocks = [block(f"Sales by region are described in the annual report of store {n}. Growth was {n}") for n in (7, 3, 9)]
    blocks.append(block("The other stores are described in the next section of this document."))
    assert "Growth was 9" in run(blocks).chunks[0].content


def test_scale_exception_written_above_stays_with_the_table():
    note = "(In millions, except number of shares, which are reflected in thousands, and per-share amounts)"
    result = table_run([["", "2025"], ["Net income", "112,010"], ["Weighted average shares", "14,948,500"]], [block(note)])
    assert note in result.chunks[0].content and "unit to check" not in result.chunks[0].content


def test_unknown_unit_of_shares_is_marked():
    lines = table_run([["(in millions)", "2025"], ["Net income", "1,000"], ["Diluted earnings per share", "5.07"],
                       ["Shares used in computing earnings per share:", ""], ["Basic", "2,762"]]).chunks[0].content.split("\n")
    assert "Net income | 1,000" in lines
    assert "Diluted earnings per share [unit to check] | 5.07" in lines and "Basic [unit to check] | 2,762" in lines


def test_long_shared_header_is_written_once_and_no_column_is_lost():
    shared = "Fair value measurements using significant unobservable inputs"
    rows = [["", *[shared] * 9], ["", *[f"Column number {i}" for i in range(9)]], ["Loans", *[str(i) for i in range(9)]]]
    content = table_run(rows, headers=(0, 1)).chunks[0].content
    assert content.count(shared) == 1 and all(f"Column number {i}" in content for i in range(9))


def test_next_part_repeats_the_open_row_headings():
    rows = [["", "2025"], ["Trading assets:", ""], ["Loans", "1"], ["Total trading assets", "1"], ["Available-for-sale securities:", ""]]
    rows += [[f"Security number {i} with a long name", f"{i},000"] for i in range(100)]
    second = table_run(rows).chunks[1].content
    assert "Row headings above: Available-for-sale securities:" in second and "Trading assets" not in second


def test_ambiguous_list_is_kept_but_not_checkboxes():
    rows = [["", "Jurisdiction of Incorporation"], ["Apple Asia Limited", "Hong Kong"], ["Apple Canada Inc.", "Canada"]]
    content = table_run(rows, headers=(0, 1), classification="ambiguous", title=None).chunks[0].content
    assert content.split("\n") == ["Columns: – | Jurisdiction of Incorporation", "Apple Asia Limited | Hong Kong", "Apple Canada Inc. | Canada"]
    boxes = [["Large accelerated filer", "☒"], ["Emerging growth company", "☐"]]
    assert not table_run(boxes, headers=(), classification="ambiguous").chunks


def test_shifted_years_are_put_back_on_their_columns():
    title = "RECONCILIATION OF GAAP TO NON-GAAP FINANCIAL MEASURES (Unaudited)"
    rows = [["", *["NVIDIA CORPORATION"] * 6], ["", *[title] * 6], ["", "October 27,", "", "July 28,", "", "October 29,", ""],
            ["", "", "2024", "", "2024", "", "2023"], ["Gross profit", "26,156", "", "22,574", "", "13,400", ""]]
    content = table_run(rows, headers=(0, 1, 2, 3)).chunks[0].content
    assert f"NVIDIA CORPORATION {title}: [October 27, 2024 | July 28, 2024 | October 29, 2023]" in content


def test_second_header_on_several_rows_keeps_its_names():
    shared = "Fair value measurements using significant unobservable inputs"
    rows = [["", "Opening", "Purchases", "Closing"], ["Loans", "1", "2", "3"], ["", shared, shared, shared],
            ["Year 2025", "Fair value at start", "", "Fair value at end"], ["", "", "Issuances", ""], ["Deposits", "4", "5", "6"]]
    content = table_run(rows, headers=(0, 2)).chunks[0].content
    assert f"Columns: Year 2025 | {shared}: [Fair value at start | Issuances | Fair value at end]\nDeposits | 4 | 5 | 6" in content


def test_values_taken_for_a_header_are_kept_as_rows():
    rows = [["", "2024", "2025"], ["Operating leases", "7.8 years", "8.7 years"], ["Finance leases", "10.4 years", "8.7 years"],
            ["Operating leases", "3.4%", "3.6%"]]
    lines = table_run(rows, headers=(0, 1, 2)).chunks[0].content.split("\n")
    assert lines[-4:] == ["Columns: – | 2024 | 2025", "Operating leases | 7.8 years | 8.7 years",
                          "Finance leases | 10.4 years | 8.7 years", "Operating leases | 3.4% | 3.6%"]


def test_label_with_its_own_unit_is_not_marked():
    rows = [["(in millions)", "2025"], ["Earnings per common share (dollars)", "6.70"], ["Dividends declared ($0.83 per share)", "(6,683)"]]
    assert "unit to check" not in table_run(rows).chunks[0].content


def test_title_written_in_a_table_announces_the_next_text():
    title = table([["Canada / Other Americas"]], headers=(), classification="ambiguous", title=None)
    result = run([block("", kind="table", table_id="t"), block("Net acreage totaled six million acres at the end of the year.")], title)
    assert result.chunks[0].content.startswith("Canada / Other Americas\nNet acreage")


def test_table_of_contents_is_not_a_section():
    text = block("Pensions are described here in enough words to be kept as a chunk.", section="Table of Contents Financial Table of Contents > Note 4. Pension")
    assert run([text]).chunks[0].context.endswith("| Note 4. Pension")


def test_control_finds_a_lost_number():
    data = table([["", "2025"], ["Net income", "1,000"]])
    document = DocumentInput("d", "", "x.htm", "primary", [block("", kind="table", table_id="t")], {"t": data})
    result = chunk_document(FILING, document)
    assert lost_numbers(document, result) == []
    result.chunks[0].content = result.chunks[0].content.replace("1,000", "")
    assert len(lost_numbers(document, result)) == 1
