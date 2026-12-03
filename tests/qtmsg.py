"""0.9.3: сообщения Qt за тест. Плохие — «QProcess: Destroyed», «setGeometry», «setPointSize»."""
from smena import qtlog

BAD = ("QProcess: Destroyed", "setGeometry", "setPointSize")


class QtMessages:
    """with QtMessages() as m: …;  m.bad — плохие сообщения за блок."""

    def __enter__(self):
        self.all = []
        qtlog.listen(self.all.append)
        return self

    def __exit__(self, *a):
        qtlog.unlisten(self.all.append)
        return False

    @property
    def bad(self):
        return [m for m in self.all if any(b in m for b in BAD)]
