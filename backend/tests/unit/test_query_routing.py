from scripts.query_routing import route_query


ENTRIES = [
    {"package_id": "01_2024_TT-BKHDT", "source_role": "primary_legal_document",
     "source_file": "Bidding_Law/01_2024_TT-BKHDT/01.docx"},
    {"package_id": "134_2026_TT-BTC", "source_role": "primary_legal_document",
     "source_file": "Bidding_Law/134_2026_TT-BTC/134.docx"},
    {"package_id": "134_2026_TT-BTC", "source_role": "form_workbook",
     "source_file": "Bidding_Law/134_2026_TT-BTC/Bang bieu.xlsx"},
    {"package_id": "134_2026_TT-BTC", "source_role": "form_document",
     "source_file": "Bidding_Law/134_2026_TT-BTC/1. Mau HSYC/1B. Mau HSYC hang hoa.docx"},
]


def test_explicit_document_and_provision_route():
    result = route_query("Theo Điều 2 Thông tư 134/2026/TT-BTC, Mẫu 4.1A là gì?", ENTRIES)
    assert result["package"] == "134_2026_TT-BTC"
    assert result["source_role"] == "primary_legal_document"


def test_explicit_workbook_route():
    result = route_query("Trong tệp bảng biểu kèm Thông tư 134/2026/TT-BTC, Biểu số 01 là gì?", ENTRIES)
    assert result["source_file"].endswith("Bang bieu.xlsx")
    assert result["sheet_candidate"]


def test_unique_form_number_routes_to_attachment():
    result = route_query("Trong bảng của Mẫu số 1B kèm Thông tư 134/2026/TT-BTC?", ENTRIES)
    assert result["source_file"].endswith("1B. Mau HSYC hang hoa.docx")


def test_unknown_and_ambiguous_references():
    assert route_query("Theo Thông tư 999/2026/TT-BTC?", ENTRIES)["missing_document"]
    result = route_query("So sánh 01/2024/TT-BKHĐT với 134/2026/TT-BTC", ENTRIES)
    assert result["package"] is None
    assert not result["missing_document"]
