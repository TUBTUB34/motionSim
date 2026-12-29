"""Observers for state that several views share. Listeners run on the UI thread, in connection order."""


class Signal:
    def __init__(self):
        self._listeners = []

    def connect(self, listener):
        """Call ``listener`` on every emit; returns a function that disconnects it."""
        self._listeners.append(listener)

        def disconnect():
            if listener in self._listeners:
                self._listeners.remove(listener)
        return disconnect

    def emit(self, *values):
        for listener in tuple(self._listeners):
            listener(*values)
