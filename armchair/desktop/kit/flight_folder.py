"""The folder choice that Flight reports and Retrieve from robot share (FLT-16)."""
from tkinter import filedialog


def choose_flight_folder(page):
    """Ask for another folder. Raises Refused while a retrieval is saving into the current one."""
    library, workspace = page.services.flights, page.services.workspace
    library.require_idle()
    start = str(library.folder) if library.folder.is_dir() else workspace.dialog_start('flights')
    chosen = filedialog.askdirectory(parent=page, title='Open another flight-report folder', initialdir=start,
                                     mustexist=True)
    if chosen:
        library.choose(chosen)
