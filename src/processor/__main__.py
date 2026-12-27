from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox

from src.processor.processing import ReadingStore, StorageError
from src.processor.ui import ProcessorWindow


if __name__ == "__main__":
    root = tk.Tk()
    db = Path(sys.executable).parent / "runtime/readings.db" if getattr(sys, "frozen", False) else None
    try:
        store = ReadingStore(db)
        store.clear_readings()
        window = ProcessorWindow(root, store)
    except StorageError as exc:
        messagebox.showerror("数据库打开失败", str(exc), parent=root)
        root.destroy()
    else:
        if "--connect" in sys.argv:
            root.after_idle(window.toggle)
        root.mainloop()
