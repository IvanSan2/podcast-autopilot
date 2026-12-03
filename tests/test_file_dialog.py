import pytest

tkinter = pytest.importorskip("tkinter")
from tkinter import filedialog  # noqa: E402

from podcast_autopilot import file_dialog  # noqa: E402


class Root:
    """Stands in for the hidden Tk window, so no test opens a real one."""

    def __init__(self):
        self.calls = []

    def withdraw(self):
        self.calls.append("withdraw")

    def attributes(self, *args):
        self.calls.append(args)

    def destroy(self):
        self.calls.append("destroy")


@pytest.fixture
def dialog(monkeypatch):
    """What the dialog was asked with; set "answer" to the path it returns ("" is Cancel)."""
    seen = {"answer": "", "root": Root()}

    def ask(**kwargs):
        seen.update(kwargs)
        return seen["answer"]

    monkeypatch.setattr(tkinter, "Tk", lambda: seen["root"])
    monkeypatch.setattr(filedialog, "askopenfilename", ask)
    return seen


def test_prints_the_chosen_path(dialog, capsys, tmp_path):
    dialog["answer"] = "C:/Музыка/my theme.mp3"
    file_dialog.main(["music", str(tmp_path)])
    assert capsys.readouterr().out.strip() == "C:/Музыка/my theme.mp3"
    assert dialog["initialdir"] == str(tmp_path) and dialog["parent"] is dialog["root"]
    assert "*.mp3" in dialog["filetypes"][0][1]
    assert ("-topmost", True) in dialog["root"].calls  # or the window opens behind the browser
    assert dialog["root"].calls[-1] == "destroy"


def test_cover_dialog_offers_images(dialog, tmp_path):
    file_dialog.main(["cover", str(tmp_path)])
    offered = dialog["filetypes"][0][1]
    assert "*.png" in offered and "*.jpg" in offered and "*.mp3" not in offered


def test_cancel_prints_no_path(dialog, capsys, tmp_path):
    file_dialog.main(["cover", str(tmp_path)])
    assert capsys.readouterr().out.strip() == ""
