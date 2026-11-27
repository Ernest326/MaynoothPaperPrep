"""Tests for the cross-year topic analysis and its UI tab."""

import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSettings

import analysis
from analysis import (
    TopicReport,
    analyse_module,
    keyword_tagger,
    make_llm_tagger,
    paper_year,
    split_questions,
)

SAMPLE_PAPERS = {
    "2022-CS101-January.pdf": """\
MAYNOOTH UNIVERSITY
Database Systems - answer all questions.
Question 1
Explain recursion and give a recursive function.
Question 2
Write an SQL query using a primary key.
""",
    "2023-CS101-January.pdf": """\
Q1 Describe a linked list and a stack.
Q2 What is recursion?
Q3 Tell us about your summer.
""",
    "2023-CS101-August.pdf": """\
1. Trace a recursive algorithm.
2. Compare TCP and UDP.
""",
}


def make_module(tmp_path, names, code="CS101"):
    """Create <tmp>/<code>/papers/ holding placeholder PDFs."""
    papers = tmp_path / code / "papers"
    papers.mkdir(parents=True)
    for name in names:
        (papers / name).write_bytes(b"%PDF-1.4")
    return tmp_path / code


def fake_extract(path):
    return SAMPLE_PAPERS[Path(path).name]


@pytest.fixture
def sample_module(tmp_path):
    return make_module(tmp_path, SAMPLE_PAPERS)


# ---------------------------------------------------------------- splitting


@pytest.mark.parametrize(
    "text",
    [
        "Question 1\nfirst\nQuestion 2\nsecond",
        "QUESTION 1: first\nquestion 2: second",
        "Q1 first\nQ2 second",
        "Q.1 first\n  Q. 2 second",
        "1. first\n2. second",
        "1) first\n2) second",
        "(a) first\n(b) second",
    ],
)
def test_split_questions_recognises_marker_styles(text):
    questions = split_questions(text)

    assert len(questions) == 2
    assert "first" in questions[0]
    assert "second" in questions[1]


def test_split_questions_keeps_sub_parts_with_their_question():
    text = "Question 1\n(a) alpha\n1. a list item\n(b) beta\nQuestion 2\n(a) gamma"

    questions = split_questions(text)

    assert len(questions) == 2
    assert "beta" in questions[0]
    assert "a list item" in questions[0]


def test_split_questions_drops_the_preamble():
    questions = split_questions("Database exam\nTime: 2 hours\n1. first")

    assert questions == ["1. first"]


def test_split_questions_merges_continuations():
    text = "Question 1\nfirst\nQuestion 1 (continued)\nmore\nQuestion 2\nsecond"

    questions = split_questions(text)

    assert len(questions) == 2
    assert "more" in questions[0]


def test_split_questions_ignores_decimals_and_inline_numbers():
    text = "1. A disk spins at\n1.5 turns, see part 2. of the notes."

    assert split_questions(text) == [text]


def test_split_questions_without_markers_returns_the_whole_text():
    assert split_questions("  Discuss deadlock.  ") == ["Discuss deadlock."]


@pytest.mark.parametrize("text", ["", "  \n ", None])
def test_split_questions_of_empty_text(text):
    assert split_questions(text) == []


# ---------------------------------------------------------------- tagging


def test_keyword_tagger_handles_case_plurals_and_line_breaks():
    topics = keyword_tagger("Compare LINKED\nLISTS with Matrices.")

    assert topics == ["Data structures", "Linear algebra"]


def test_keyword_tagger_matches_whole_words_only():
    assert keyword_tagger("The haystack was photographed.") == []


def fake_client(replies):
    """An OpenAI-like client answering with each reply or raising it."""
    calls = []
    pending = iter(replies)

    def create(**kwargs):
        calls.append(kwargs)
        reply = next(pending)
        if isinstance(reply, Exception):
            raise reply
        message = SimpleNamespace(content=reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    return client, calls


def test_llm_tagger_keeps_only_known_topics():
    client, calls = fake_client(
        ['```json\n["recursion", "Made up", "Graphs", "Graphs"]\n```']
    )
    tagger = make_llm_tagger("", "some/model", client=client)

    assert tagger("question text") == ["Recursion", "Graphs"]
    assert calls[0]["model"] == "some/model"
    assert calls[0]["messages"][-1]["content"] == "question text"
    assert tagger.fallback_count == 0


@pytest.mark.parametrize(
    "reply", [None, "no idea", "[not json]", RuntimeError("offline")]
)
def test_llm_tagger_falls_back_to_keywords(reply):
    client, _ = fake_client([reply])
    tagger = make_llm_tagger("", client=client)

    assert tagger("Explain recursion") == ["Recursion"]
    assert tagger.fallback_count == 1


def test_llm_tagger_stops_calling_after_repeated_failures():
    client, calls = fake_client([RuntimeError("401")] * analysis.LLM_FAILURE_LIMIT)
    tagger = make_llm_tagger("", client=client)

    for _ in range(analysis.LLM_FAILURE_LIMIT + 2):
        assert tagger("Explain recursion") == ["Recursion"]

    assert len(calls) == analysis.LLM_FAILURE_LIMIT
    assert tagger.fallback_count == analysis.LLM_FAILURE_LIMIT + 2


def test_llm_tagger_is_unavailable_without_a_key():
    assert make_llm_tagger("") is None


# ---------------------------------------------------------------- analysis


@pytest.mark.parametrize(
    ("filename", "year"),
    [
        ("2023-CS101-January.pdf", 2023),
        ("CS101_2021.pdf", 2021),
        ("CS101-January.pdf", None),
        ("20231201-paper.pdf", None),
    ],
)
def test_paper_year(filename, year):
    assert paper_year(filename) == year


def test_analyse_module_reports_topics_and_years(sample_module):
    report = analyse_module(sample_module, fake_extract)

    assert report.module == "CS101"
    assert report.years == [2022, 2023]
    assert (report.papers, report.questions, report.untagged) == (3, 7, 1)
    assert report.skipped == []

    recursion = report.topics[0]
    assert recursion == {
        "name": "Recursion",
        "years": [2022, 2023],
        "count": 3,
        "year_counts": {2022: 1, 2023: 2},
    }
    topics = {topic["name"]: topic for topic in report.topics}
    assert topics["Databases"]["years"] == [2022]
    assert topics["Networking"]["years"] == [2023]


def test_analyse_module_accepts_a_string_path_and_nested_papers(tmp_path):
    module = make_module(tmp_path, [])
    nested = module / "papers" / "old"
    nested.mkdir()
    (nested / "2020-CS101.PDF").write_bytes(b"%PDF-1.4")
    (module / "papers" / "notes.txt").write_text("2020")
    (module / "outside-2019.pdf").write_bytes(b"%PDF-1.4")

    report = analyse_module(str(module), lambda path: "1. recursion")

    assert report.papers == 1
    assert report.years == [2020]


def test_analyse_module_uses_an_injected_tagger(sample_module):
    report = analyse_module(
        sample_module, fake_extract, tagger=lambda question: ["Custom", "Custom"]
    )

    assert [topic["name"] for topic in report.topics] == ["Custom"]
    assert report.topics[0]["count"] == report.questions


def test_analyse_module_records_skipped_papers(tmp_path):
    module = make_module(
        tmp_path, ["2020-bad.pdf", "2021-scan.pdf", "2022-good.pdf", "undated.pdf"]
    )

    def extract(path):
        if path.name == "2020-bad.pdf":
            raise ValueError("corrupt")
        return "" if path.name == "2021-scan.pdf" else "1. recursion"

    report = analyse_module(module, extract)

    assert report.years == [2022]
    assert report.papers == 1
    assert report.skipped == [
        "2020-bad.pdf: text extraction failed (corrupt)",
        "2021-scan.pdf: no text found",
        "undated.pdf: no year in the filename",
    ]


def test_analyse_module_with_no_papers(tmp_path):
    report = analyse_module(make_module(tmp_path, []), fake_extract)

    assert (report.years, report.topics, report.papers) == ([], [], 0)


def test_analyse_module_requires_a_papers_folder(tmp_path):
    with pytest.raises(FileNotFoundError):
        analyse_module(tmp_path, fake_extract)


def test_analyse_module_defaults_to_ai_extract_text(sample_module, monkeypatch):
    fake_ai = types.ModuleType("ai")
    fake_ai.extract_text = fake_extract
    monkeypatch.setitem(sys.modules, "ai", fake_ai)

    assert analyse_module(sample_module).papers == 3


def test_analyse_module_reports_a_missing_extractor(sample_module, monkeypatch):
    monkeypatch.setitem(sys.modules, "ai", types.ModuleType("ai"))

    with pytest.raises(ImportError):
        analyse_module(sample_module)


# ---------------------------------------------------------------- markdown


def test_to_markdown_renders_a_table(sample_module):
    markdown_text = analyse_module(sample_module, fake_extract).to_markdown()

    assert markdown_text.startswith("# Topic analysis: CS101\n")
    assert "| Topic | Years seen | Questions | 2022 | 2023 |" in markdown_text
    assert "| --- | ---: | ---: | ---: | ---: |" in markdown_text
    assert "| Recursion | 2 of 2 | 3 | 1 | 2 |" in markdown_text
    assert "| Databases | 1 of 2 | 1 | 1 | - |" in markdown_text


def test_to_markdown_renders_as_an_html_table(sample_module):
    import markdown

    html = markdown.markdown(
        analyse_module(sample_module, fake_extract).to_markdown(),
        extensions=["tables"],
    )

    assert "<table>" in html
    assert "<td>Recursion</td>" in html


def test_to_markdown_escapes_pipes_and_lists_problems():
    topic = {"name": "A|B", "years": [2020], "count": 1, "year_counts": {2020: 1}}
    report = TopicReport(
        "CS101", [2020], [topic], skipped=["x.pdf: broken"], notes=["A caveat."]
    )

    markdown_text = report.to_markdown()

    assert "A\\|B" in markdown_text
    assert "## Notes\n\n- A caveat." in markdown_text
    assert "## Skipped papers\n\n- x.pdf: broken" in markdown_text


def test_to_markdown_without_topics():
    assert "No topics were found." in TopicReport("CS101").to_markdown()


# ---------------------------------------------------------------- UI tab


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    """A MainWindow isolated from the network, real settings and the keychain."""
    QSettings.setDefaultFormat(QSettings.IniFormat)
    for scope, name in (
        (QSettings.UserScope, "settings"),
        (QSettings.SystemScope, "system-settings"),
    ):
        QSettings.setPath(QSettings.IniFormat, scope, str(tmp_path / name))

    # Point the tab at an empty folder before construction, or it scans the
    # repo's real ./papers directory and enables the Analyse button.
    settings = QSettings("MaynoothPaperPrep", "MaynoothPaperPrep")
    settings.setValue("paths/output_folder", str(tmp_path / "output"))
    settings.sync()

    from ui import windows

    monkeypatch.setattr(windows.ModelListWorker, "start", lambda self: None)
    monkeypatch.setattr(windows, "keyring", None)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    main_window = windows.MainWindow()
    qtbot.addWidget(main_window)
    main_window.output_folder = str(tmp_path / "output")
    yield main_window
    main_window.close()


@pytest.fixture
def tab(window, tmp_path):
    """The analysis tab pointed at a sample output directory."""
    make_module(tmp_path / "output", SAMPLE_PAPERS)
    window.topic_tab.extract_text = fake_extract
    window.topic_tab.refresh_modules()
    return window.topic_tab


def run_analysis(qtbot, tab):
    tab.start_analysis()
    qtbot.waitUntil(tab.analyse_button.isEnabled, timeout=5000)


def test_topic_tab_is_added_after_the_existing_tabs(window):
    titles = [window.tabs.tabText(index) for index in range(window.tabs.count())]

    assert titles == [
        "Login Info",
        "Downloads / Module Selection",
        "AI Generation",
        "Topic Analysis",
    ]
    assert not window.topic_tab.analyse_button.isEnabled()
    assert not window.topic_tab.export_button.isEnabled()
    assert "No downloaded modules" in window.topic_tab.summary_label.text()


def test_topic_tab_lists_only_modules_with_papers(tab, tmp_path):
    (tmp_path / "output" / "EMPTY").mkdir()
    tab.refresh_modules()

    assert tab.module_select.count() == 1
    assert tab.module_select.currentText() == "CS101"


def test_topic_tab_renders_the_table(qtbot, tab):
    run_analysis(qtbot, tab)

    headers = [
        tab.table.horizontalHeaderItem(column).text()
        for column in range(tab.table.columnCount())
    ]
    first_row = [
        tab.table.item(0, column).text() for column in range(tab.table.columnCount())
    ]
    assert headers == ["Topic", "Years seen", "Questions", "2022", "2023"]
    assert first_row == ["Recursion", "2 of 2", "3", "1", "2"]
    assert tab.table.rowCount() == len(tab.report.topics)
    assert tab.export_button.isEnabled()


def test_topic_tab_does_not_block_while_analysing(qtbot, tab):
    release = threading.Event()
    threads = []

    def slow_extract(path):
        threads.append(threading.current_thread())
        assert release.wait(5)
        return fake_extract(path)

    tab.extract_text = slow_extract
    tab.start_analysis()

    # start_analysis returned although extraction is still waiting
    assert tab.worker.isRunning()
    assert not tab.analyse_button.isEnabled()
    tab.refresh_modules()
    assert not tab.analyse_button.isEnabled()

    release.set()
    qtbot.waitUntil(tab.analyse_button.isEnabled, timeout=5000)
    assert threads[0] is not threading.main_thread()
    assert tab.report.papers == 3


def test_closing_the_window_stops_a_running_analysis(qtbot, window, tab):
    started = threading.Event()
    release = threading.Event()

    def slow_extract(path):
        started.set()
        assert release.wait(5)
        return fake_extract(path)

    tab.extract_text = slow_extract
    tab.start_analysis()
    assert started.wait(5)
    timer = threading.Timer(0.1, release.set)
    timer.start()

    window.close()

    assert not tab.worker.isRunning()
    timer.join()
    qtbot.wait(10)
    assert tab.report is None


def test_topic_tab_shows_failures(qtbot, tab, monkeypatch):
    monkeypatch.setitem(sys.modules, "ai", types.ModuleType("ai"))
    tab.extract_text = None

    run_analysis(qtbot, tab)

    assert "PDF text extraction is unavailable" in tab.summary_label.text()
    assert not tab.export_button.isEnabled()


def test_topic_tab_exports_markdown(qtbot, tab, tmp_path, monkeypatch):
    from ui import windows

    run_analysis(qtbot, tab)
    target = tmp_path / "report.md"
    monkeypatch.setattr(
        windows.QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (str(target), ""),
    )

    tab.export_markdown()

    assert target.read_text(encoding="utf-8") == tab.report.to_markdown()


def test_topic_tab_llm_tagging_needs_a_key(tab, monkeypatch):
    from ui import windows

    warnings = []
    monkeypatch.setattr(
        windows.QMessageBox, "warning", lambda *args: warnings.append(args[1])
    )
    tab.llm_check.setChecked(True)

    tab.start_analysis()

    assert warnings == ["API key required"]
    assert tab.worker is None


def test_topic_tab_llm_tagging_notes_fallbacks(qtbot, window, tab, monkeypatch):
    client, _ = fake_client([RuntimeError("401")] * analysis.LLM_FAILURE_LIMIT)
    requested = []

    def fake_factory(api_key, model):
        requested.append((api_key, model))
        return make_llm_tagger(api_key, model, client=client)

    monkeypatch.setattr(analysis, "make_llm_tagger", fake_factory)
    window.api_key_input.setText("test-key")
    window.model_select.setCurrentText("some/model")
    tab.llm_check.setChecked(True)

    run_analysis(qtbot, tab)

    assert requested == [("test-key", "some/model")]
    assert "LLM tagging failed for 7 of 7 questions" in tab.summary_label.text()
    assert "LLM tagging failed" in tab.report.to_markdown()
