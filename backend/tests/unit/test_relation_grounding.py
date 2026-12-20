import pytest

from backend.app.graph.grounding import ground_question
from backend.app.graph.relation_grounding import requested_relation

FORM = [{"kind": "attachment_file"}]
ARTICLE = [{"kind": "article"}]


@pytest.mark.parametrize(("question", "candidates", "relation"), [
    ("Mẫu 3A thuộc thông tư nào?", FORM, "ATTACHED_TO"),
    ("Mẫu 3A ban hành kèm theo thông tư nào?", FORM, "ATTACHED_TO"),
    ("Điều 2 thuộc Chương nào?", ARTICLE, "CONTAINS"),
    ("Văn bản A thay thế văn bản B?", [], "THAY_THE"),
    ("Văn bản A bãi bỏ văn bản B?", [], "BAI_BO"),
])
def test_explicit_relation_type(question, candidates, relation):
    result = requested_relation(question, candidates)
    assert result["status"] == "identified"
    assert result["type"] == relation


def test_no_relationship_claim_from_entity_mentions_alone():
    assert requested_relation("Mẫu 3A là gì?", FORM)["status"] == "no_relation_mention"
    assert requested_relation("Mẫu 3A thuộc loại hồ sơ nào?", FORM)["status"] == \
        "no_relation_mention"
    assert requested_relation("Mẫu 3A thuộc Điều 2?", FORM + ARTICLE)["status"] == \
        "ambiguous_relation"
    assert requested_relation("Văn bản A bị thay thế bởi văn bản B?", [])[
        "status"] == "unsupported_direction"


def test_every_explicit_entity_must_match_the_graph():
    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def run(self, *_):
            return [
                {"id": "doc", "kind": "document", "label": "", "title": "",
                 "package_id": "01_2024_TT-BKHDT", "source_file": "law.docx"},
                {"id": "form", "kind": "attachment_file", "label": "", "title": "",
                 "package_id": "01_2024_TT-BKHDT", "source_file": "Mau so 3A.doc"},
                {"id": "article", "kind": "article", "label": "2", "title": "",
                 "package_id": "01_2024_TT-BKHDT", "source_file": "law.docx"},
            ]

    class Driver:
        def session(self, **_):
            return Session()

    driver = Driver()
    assert ground_question(driver, "Mẫu 3A và Mẫu 3B thuộc văn bản nào?")[
        "status"] == "no_match"
    assert ground_question(driver, "Điều 2 và Điều 9 thuộc Chương nào?")[
        "status"] == "no_match"
    assert ground_question(driver, "Thông tư 01/2024/TT-BKHĐT thay thế Thông tư 99/2030/TT-BTC?")[
        "status"] == "not_in_corpus"
