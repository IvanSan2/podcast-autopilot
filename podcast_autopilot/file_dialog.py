"""The system's "open file" window, as a process of its own: python -m podcast_autopilot.file_dialog <kind> <folder>

Prints the chosen path, or an empty line after Cancel. The settings page starts it through ui_actions.pick_file:
Tk has to own the main thread of its process, and inside the page's process it can bring the whole server down.
"""
import sys
import tkinter
from tkinter import filedialog

KINDS = {"cover": ("Cover image", "Images", "*.jpg *.jpeg *.png"),
         "music": ("Background music", "Audio", "*.mp3 *.wav *.m4a *.ogg *.flac")}


def main(argv: list[str]) -> None:
    kind, folder = argv
    title, label, patterns = KINDS[kind]
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)  # otherwise the window opens behind the browser
    try:
        print(filedialog.askopenfilename(parent=root, title=title, initialdir=folder,
                                         filetypes=[(label, patterns), ("All files", "*.*")]))
    finally:
        root.destroy()


if __name__ == "__main__":
    main(sys.argv[1:])
