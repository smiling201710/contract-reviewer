"""Màn hình "Điều luật": nạp khi mở, tìm theo số và nội dung, hiện rõ hiệu lực."""

import pytest
from cr_client.ui.law_view import LawView
from cr_client.ui.main_window import MainWindow


@pytest.fixture
def view(qtbot):
    v = LawView()
    qtbot.addWidget(v)
    v.resize(860, 640)
    v.show()
    return v


def search(view, text):
    view.query.setText(text)
    view.refresh()
    return [view.list.item(i).text() for i in range(view.list.count())]


def test_loads_only_when_opened(qtbot, ctx):
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    w.resize(960, 700)
    w.show()
    assert w.laws.index is None
    w.switchTo(w.laws)
    qtbot.waitUntil(lambda: w.laws.index is not None, timeout=5000)
    assert w.laws.list.count() == 1473
    # cửa sổ hẹp nhất 960 px, trừ thanh điều hướng
    assert w.laws.minimumSizeHint().width() <= 900
    w.review.wait_for_thread()


def test_choose_law_and_search_by_number(view):
    assert view.law_box.count() == 5
    view.law_box.setCurrentIndex(1)
    assert view.list.count() == 324
    rows = search(view, "301")
    assert len(rows) == 1 and rows[0].startswith("Điều 301 (hết hiệu lực sau 31/12/2027)")
    assert view.title_label.text() == "Điều 301 Luật Thương mại 2005. Mức phạt vi phạm"
    assert "không quá 8%" in view.text.toPlainText()
    assert "31/12/2027" in view.state_label.text() and "27/2026/QH16" in view.note_label.text()
    assert view.source_btn.isEnabled() and view.source_btn.toolTip().startswith("https://")


def test_search_by_words_typed_with_delay(view, qtbot):
    view.query.setText("thời gian thử việc")
    qtbot.waitUntil(lambda: view.list.count() < 1473, timeout=3000)
    assert view.current.code == "BLLD2019-25"
    assert view.list.item(0).text().startswith("Điều 25 BLLĐ. ")
    view.list.setCurrentRow(1)
    assert view.current.code != "BLLD2019-25"


def test_repealed_and_changing_articles_are_marked(view):
    rows = search(view, "Điều 103 Luật Thương mại")
    assert rows == ["Điều 103 LTM (đã bãi bỏ). Quyền quảng cáo thương mại"]
    assert view.state_label.text().startswith("ĐÃ BỊ BÃI BỎ từ 01/01/2026")
    assert "75/2025/QH15" in view.note_label.text()
    assert "sửa đổi từ 01/03/2027" in search(view, "Điều 148 SHTT")[0]


def test_nothing_found(view):
    assert search(view, "zzzz") == []
    assert view.count_label.text().startswith("Không tìm thấy") and view.current is None
    assert view.text.toPlainText() == "" and not view.source_btn.isEnabled()
