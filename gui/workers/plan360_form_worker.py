from PySide6.QtCore import QObject, Signal
from plan360_form.make_fillable import convert


class Plan360FormWorker(QObject):
    """Converts one Plan 360 report to its fillable copy off the UI thread
    (a long report takes a few seconds)."""

    succeeded = Signal(object)  # {"pages_in", "pages_out", "items", "amounts"}
    failed = Signal(str)        # a message fit to show to the person

    def __init__(self, source, output):
        super().__init__()
        self.source = source
        self.output = output

    def run(self):
        try:
            pages_in, pages_out, items, amounts = convert(self.source, self.output)
        except ValueError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"Something went wrong creating the form: {exc}")
        else:
            self.succeeded.emit({
                "pages_in": pages_in,
                "pages_out": pages_out,
                "items": items,
                "amounts": amounts,
            })
