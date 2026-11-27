"""Tests for the AI study-material pipeline and its AI tab wiring.

No test touches the network or the OS keychain. PDFs are generated on the fly.
"""

import shutil
from types import SimpleNamespace

import httpx
import openai
import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from PySide6.QtCore import QSettings

import ai
from ui import windows

PAPER_TEXT = "Question 1: Explain the difference between a process and a thread."


# ==========================================================================
# Helpers
# ==========================================================================
def make_pdf(path, *page_texts):
    """Write a minimal PDF with one text-layer page per string."""
    count = len(page_texts)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(count))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(page_texts):
        stream = f"BT /F1 12 Tf 36 700 Td ({text}) Tj ET" if text else ""
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")

    body = b"%PDF-1.4\n"
    offsets = []
    for number, content in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{content}\nendobj\n".encode("latin-1")
    xref = f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    xref += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    trailer = (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{len(body)}\n%%EOF\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body + (xref + trailer).encode("latin-1"))
    return path


def reply(content, finish_reason="stop"):
    """Build an object shaped like a chat completion response."""
    choice = SimpleNamespace(
        message=SimpleNamespace(content=content), finish_reason=finish_reason
    )
    return SimpleNamespace(choices=[choice])


@pytest.fixture
def fake_openai(monkeypatch):
    """Replace the OpenAI client; queue replies or exceptions in ``results``."""
    state = SimpleNamespace(results=[], requests=[], client_kwargs=None)

    def create(**kwargs):
        state.requests.append(kwargs)
        result = (
            state.results.pop(0)
            if state.results
            else reply(f"Generated reply {len(state.requests)}")
        )
        if isinstance(result, Exception):
            raise result
        return result

    def client(**kwargs):
        state.client_kwargs = kwargs
        completions = SimpleNamespace(create=create)
        return SimpleNamespace(chat=SimpleNamespace(completions=completions))

    monkeypatch.setattr(ai.openai, "OpenAI", client)
    return state


@pytest.fixture
def no_ocr(monkeypatch):
    """Fail the test if OCR is attempted."""

    def unexpected(*args):
        pytest.fail("OCR should not run for a page with a text layer")

    monkeypatch.setattr(ai, "_ocr_page", unexpected)


@pytest.fixture
def module_dir(tmp_path):
    """A module folder laid out the way the scraper saves it."""
    folder = tmp_path / "CS999"
    make_pdf(folder / "papers" / "2024-CS999-January.pdf", PAPER_TEXT)
    make_pdf(
        folder / "papers" / "2025-CS999-January.pdf",
        "Question 2: Describe how a page table translates an address.",
    )
    return folder


# ==========================================================================
# extract_text
# ==========================================================================
def test_extract_text_reads_every_page(tmp_path, no_ocr):
    path = make_pdf(
        tmp_path / "paper.pdf",
        PAPER_TEXT,
        "Question 2: Define a deadlock and give one example.",
    )

    text = ai.extract_text(str(path))

    assert "process and a thread" in text
    assert "Define a deadlock" in text
    assert text.index("Question 1") < text.index("Question 2")


def test_extract_text_ocrs_only_the_pages_without_text(tmp_path, monkeypatch):
    path = make_pdf(tmp_path / "paper.pdf", PAPER_TEXT, "", "7")
    calls = []

    def fake_ocr(pdf_path, page_number):
        calls.append(page_number)
        return f"Scanned content recovered from page {page_number}"

    monkeypatch.setattr(ai, "_ocr_page", fake_ocr)

    text = ai.extract_text(path)

    assert calls == [2, 3]
    assert "process and a thread" in text
    assert "recovered from page 2" in text
    assert "recovered from page 3" in text


def test_extract_text_keeps_text_layer_when_ocr_fails(tmp_path, monkeypatch):
    path = make_pdf(tmp_path / "paper.pdf", PAPER_TEXT, "Page 2")

    def broken_ocr(*args):
        raise RuntimeError("tesseract is not installed")

    monkeypatch.setattr(ai, "_ocr_page", broken_ocr)

    assert "Page 2" in ai.extract_text(path)


def test_extract_text_reports_ocr_failure_when_nothing_is_readable(
    tmp_path, monkeypatch
):
    path = make_pdf(tmp_path / "scan.pdf", "")

    def broken_ocr(*args):
        raise RuntimeError("tesseract is not installed")

    monkeypatch.setattr(ai, "_ocr_page", broken_ocr)

    with pytest.raises(ai.PDFExtractionError, match="tesseract is not installed"):
        ai.extract_text(path)


@pytest.mark.skipif(
    not (shutil.which("tesseract") and shutil.which("pdftoppm")),
    reason="needs the tesseract and poppler binaries",
)
def test_extract_text_ocrs_a_real_scanned_pdf(tmp_path):
    image = Image.new("RGB", (1700, 500), "white")
    ImageDraw.Draw(image).text(
        (80, 180),
        "OPERATING SYSTEMS EXAM",
        fill="black",
        font=ImageFont.load_default(size=96),
    )
    path = tmp_path / "scan.pdf"
    image.save(path, resolution=200)

    assert "OPERATING SYSTEMS" in ai.extract_text(path).upper()


def test_extract_text_rejects_a_missing_file(tmp_path):
    with pytest.raises(ai.PDFExtractionError, match="File not found"):
        ai.extract_text(tmp_path / "absent.pdf")


@pytest.mark.parametrize("content", [b"", b"<html>Please log in</html>"])
def test_extract_text_rejects_files_that_are_not_pdfs(tmp_path, content):
    path = tmp_path / "broken.pdf"
    path.write_bytes(content)

    with pytest.raises(ai.PDFExtractionError, match="broken.pdf"):
        ai.extract_text(path)


def test_extract_text_rejects_password_protected_pdfs(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret", algorithm="RC4-128")
    path = tmp_path / "locked.pdf"
    with open(path, "wb") as handle:
        writer.write(handle)

    with pytest.raises(ai.PDFExtractionError, match="password protected"):
        ai.extract_text(path)


# ==========================================================================
# generate_study_material
# ==========================================================================
def test_generate_writes_all_kinds_next_to_the_papers(module_dir, fake_openai, no_ocr):
    output = ai.generate_study_material(module_dir, " sk-test ", "vendor/model")

    assert output == module_dir / "study_material.md"
    markdown = output.read_text(encoding="utf-8")
    assert markdown.startswith("# CS999 Study Material")
    for number, heading in enumerate(
        ["Study Plan", "Sample Questions", "Flashcards"], start=1
    ):
        assert f"## {heading}\n\nGenerated reply {number}" in markdown

    assert fake_openai.client_kwargs["base_url"] == "https://openrouter.ai/api/v1"
    assert fake_openai.client_kwargs["api_key"] == "sk-test"
    assert len(fake_openai.requests) == 3
    prompts = [request["messages"][-1]["content"] for request in fake_openai.requests]
    assert len(set(prompts)) == 3
    for request, prompt in zip(fake_openai.requests, prompts):
        assert request["model"] == "vendor/model"
        assert "process and a thread" in prompt
        assert "page table" in prompt
        # Newest paper first
        assert prompt.index("2025-CS999") < prompt.index("2024-CS999")
    assert sorted(p.name for p in module_dir.iterdir()) == [
        "papers",
        "study_material.md",
    ]


def test_generate_honours_the_requested_kinds(module_dir, fake_openai):
    output = ai.generate_study_material(
        str(module_dir), "sk-test", "vendor/model", ["flashcards", "flashcards"]
    )

    markdown = output.read_text(encoding="utf-8")
    assert "## Flashcards" in markdown
    assert "## Study Plan" not in markdown
    assert len(fake_openai.requests) == 1


def test_generate_names_the_module_when_given_the_papers_folder(
    module_dir, fake_openai
):
    output = ai.generate_study_material(
        module_dir / "papers", "sk-test", "vendor/model", ["plan"]
    )

    assert output.parent == module_dir / "papers"
    assert output.read_text(encoding="utf-8").startswith("# CS999 Study Material")


def test_generate_skips_unreadable_papers_and_says_so(module_dir, fake_openai):
    (module_dir / "papers" / "2023-CS999-Autumn.PDF").write_bytes(b"not a pdf")

    output = ai.generate_study_material(module_dir, "sk-test", "m", ["plan"])

    assert "Skipped (unreadable): 2023-CS999-Autumn.PDF" in output.read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("api_key", ["", "   ", None])
def test_generate_requires_an_api_key(module_dir, fake_openai, api_key):
    with pytest.raises(ai.MissingAPIKeyError):
        ai.generate_study_material(module_dir, api_key, "vendor/model")

    assert fake_openai.requests == []


@pytest.mark.parametrize(
    ("model", "kinds"), [("", None), ("m", []), ("m", ["plan", "essay"])]
)
def test_generate_rejects_bad_arguments(module_dir, fake_openai, model, kinds):
    with pytest.raises(ValueError):
        ai.generate_study_material(module_dir, "sk-test", model, kinds)

    assert fake_openai.requests == []


def test_generate_rejects_missing_and_empty_folders(tmp_path, fake_openai):
    with pytest.raises(ai.AIError, match="not found"):
        ai.generate_study_material(tmp_path / "absent", "sk-test", "m")
    with pytest.raises(ai.AIError, match="No PDF papers"):
        ai.generate_study_material(tmp_path, "sk-test", "m")


def test_generate_fails_when_no_paper_is_readable(tmp_path, fake_openai):
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf")

    with pytest.raises(ai.PDFExtractionError):
        ai.generate_study_material(tmp_path, "sk-test", "m")

    assert fake_openai.requests == []


def _api_error(cls, status):
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    response = httpx.Response(status, request=request)
    return cls("boom", response=response, body=None)


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (
            openai.APIConnectionError(request=httpx.Request("POST", "https://x.test")),
            "Could not reach OpenRouter",
        ),
        (
            openai.APITimeoutError(request=httpx.Request("POST", "https://x.test")),
            "Could not reach OpenRouter",
        ),
        (_api_error(openai.AuthenticationError, 401), "rejected the API key"),
        (_api_error(openai.RateLimitError, 429), "request failed"),
        (ValueError("bad json"), "invalid response"),
        (SimpleNamespace(choices=None, error="provider down"), "provider down"),
        (reply("  "), "empty"),
    ],
)
def test_generate_failure_leaves_existing_output_alone(
    module_dir, fake_openai, failure, message
):
    existing = module_dir / "study_material.md"
    existing.write_text("previous run", encoding="utf-8")
    # The first request succeeds so the failure happens part way through
    fake_openai.results = [reply("a plan"), failure]

    with pytest.raises(ai.GenerationError, match=message):
        ai.generate_study_material(module_dir, "sk-test", "m")

    assert existing.read_text(encoding="utf-8") == "previous run"


def test_generate_marks_replies_cut_off_by_the_token_limit(module_dir, fake_openai):
    fake_openai.results = [reply("half a pla", finish_reason="length")]

    output = ai.generate_study_material(module_dir, "sk-test", "m", ["plan"])

    assert "cut off" in output.read_text(encoding="utf-8")


def test_generate_shortens_long_papers_and_says_so(
    module_dir, fake_openai, monkeypatch
):
    monkeypatch.setattr(ai, "MAX_SOURCE_CHARS", 40)

    output = ai.generate_study_material(module_dir, "sk-test", "m", ["plan"])

    assert "Shortened to fit the prompt" in output.read_text(encoding="utf-8")
    prompt = fake_openai.requests[0]["messages"][-1]["content"]
    assert "2024-CS999" in prompt and "2025-CS999" in prompt
    assert "process and a thread" not in prompt


def test_fit_to_budget_gives_unused_space_to_longer_papers():
    documents = [("long", "a" * 100), ("short", "b" * 10), ("mid", "c" * 50)]

    fitted, truncated = ai._fit_to_budget(documents, 90)

    assert [(name, len(text)) for name, text in fitted] == [
        ("long", 40),
        ("short", 10),
        ("mid", 40),
    ]
    assert truncated == ["long", "mid"]


# ==========================================================================
# AI tab wiring
# ==========================================================================
@pytest.fixture
def dialogs(monkeypatch):
    """Record message boxes instead of showing them."""
    shown = []
    for kind in ("warning", "information", "critical"):
        monkeypatch.setattr(
            windows.QMessageBox,
            kind,
            lambda parent, title, text, kind=kind: shown.append((kind, title, text)),
        )
    return shown


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    """A MainWindow isolated from the network, real settings and keychain."""
    QSettings.setDefaultFormat(QSettings.IniFormat)
    for scope in (QSettings.UserScope, QSettings.SystemScope):
        QSettings.setPath(QSettings.IniFormat, scope, str(tmp_path / "settings"))
    monkeypatch.setattr(windows, "keyring", None)
    monkeypatch.setattr(windows.ModelListWorker, "start", lambda self: None)

    main_window = windows.MainWindow()
    qtbot.addWidget(main_window)
    main_window.api_key_input.setText("sk-test")
    main_window.model_select.setCurrentText("vendor/model")
    yield main_window
    main_window.close()


def choose_file(monkeypatch, path):
    monkeypatch.setattr(
        windows.QFileDialog, "getOpenFileName", lambda *args: (str(path), "")
    )


def choose_folder(monkeypatch, path):
    monkeypatch.setattr(
        windows.QFileDialog, "getExistingDirectory", lambda *args: str(path)
    )


def test_add_file_appends_pdf_text_as_a_user_message(
    window, qtbot, tmp_path, monkeypatch, dialogs
):
    path = make_pdf(tmp_path / "paper.pdf", "Is x<y and y>z? Explain your answer.")
    choose_file(monkeypatch, path)

    window.add_file()
    qtbot.waitUntil(lambda: bool(window.messages))

    assert window.messages[0]["role"] == "user"
    assert "paper.pdf" in window.messages[0]["content"]
    assert "x<y and y>z" in window.messages[0]["content"]
    # Shown literally rather than being parsed as HTML
    assert "x<y and y>z" in window.message_list.toPlainText()
    assert window.add_file_button.isEnabled()
    assert dialogs == []


def test_add_file_warns_about_an_unreadable_pdf(
    window, qtbot, tmp_path, monkeypatch, dialogs
):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"not a pdf")
    choose_file(monkeypatch, path)

    window.add_file()
    qtbot.waitUntil(lambda: bool(dialogs))

    assert dialogs[0][:2] == ("warning", "Could not read file")
    assert window.messages == []
    assert window.add_file_button.isEnabled()


def test_file_read_during_a_reply_is_added_after_it(window, dialogs):
    window.messages = [{"role": "user", "content": "question"}]
    window.send_button.setEnabled(False)

    window._on_file_extracted("/tmp/paper.pdf", "paper text")
    assert len(window.messages) == 1

    window._on_chat_completed("answer")

    assert [message["role"] for message in window.messages] == [
        "user",
        "assistant",
        "user",
    ]
    assert "paper text" in window.messages[-1]["content"]


def test_send_is_ignored_while_a_reply_is_streaming(window, monkeypatch):
    monkeypatch.setattr(
        windows.OpenRouterWorker, "start", lambda self: pytest.fail("started")
    )
    window.send_button.setEnabled(False)
    window.message_input.setText("again")

    window.send_message()

    assert window.messages == []


def test_chat_network_failure_shows_a_message_box(window, dialogs):
    window.send_button.setEnabled(False)

    window._on_chat_error("OpenRouter error: Connection error.")

    assert dialogs == [
        ("warning", "AI request failed", "OpenRouter error: Connection error.")
    ]
    assert window.send_button.isEnabled()


def test_generate_button_reports_the_output_path(
    window, qtbot, module_dir, monkeypatch, fake_openai, dialogs
):
    choose_folder(monkeypatch, module_dir)

    window.generate_button.click()
    qtbot.waitUntil(lambda: bool(dialogs))

    kind, _, text = dialogs[0]
    assert kind == "information"
    assert str(module_dir / "study_material.md") in text
    assert (module_dir / "study_material.md").is_file()
    assert window.generate_button.isEnabled()


def test_generate_button_shows_network_failures(
    window, qtbot, module_dir, monkeypatch, fake_openai, dialogs
):
    choose_folder(monkeypatch, module_dir)
    fake_openai.results = [
        openai.APIConnectionError(request=httpx.Request("POST", "https://x.test"))
    ]

    window.generate_button.click()
    qtbot.waitUntil(lambda: bool(dialogs))

    assert dialogs[0][:2] == ("warning", "Generation failed")
    assert "Could not reach OpenRouter" in dialogs[0][2]
    assert window.generate_button.isEnabled()


def test_generate_button_requires_an_api_key(window, monkeypatch, dialogs):
    monkeypatch.setattr(
        windows.QFileDialog,
        "getExistingDirectory",
        lambda *args: pytest.fail("dialog opened without an API key"),
    )
    window.api_key_input.clear()

    window.generate_button.click()

    assert dialogs[0][:2] == ("warning", "API key required")
    assert window.study_worker is None
