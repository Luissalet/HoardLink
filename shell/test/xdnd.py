"""A program that something is dragged from, for the tests on Linux: it speaks XDND to whatever window is under the pointer at each
step, also to one that has just appeared. ``Drag(display).start({type: bytes})``, then ``move(x, y)`` as often as wanted, ``drop()``."""
import time

from Xlib import X, Xatom, display
from Xlib.ext import xtest
from Xlib.protocol import event


class Drag:
    def __init__(self, name: str):
        self.d = display.Display(name)
        self.root = self.d.screen().root
        self.win = self.root.create_window(0, 0, 10, 10, 0, X.CopyFromParent, event_mask=X.PropertyChangeMask)
        self.target, self.accepts, self.finished = None, False, False

    def atom(self, name: str) -> int:
        return self.d.intern_atom(name)

    def start(self, data: dict) -> None:
        self.data = {self.atom(k): v for k, v in data.items()}
        self.win.set_selection_owner(self.atom("XdndSelection"), X.CurrentTime)
        self.win.change_property(self.atom("XdndTypeList"), Xatom.ATOM, 32, list(self.data))
        xtest.fake_input(self.d, X.ButtonPress, 1)
        self.d.sync()

    def under(self):
        window, found = self.root, None
        while True:
            child = window.query_pointer().child
            if not child:
                return found
            window = child
            if window.get_full_property(self.atom("XdndAware"), X.AnyPropertyType):
                found = window

    def say(self, name: str, *values: int) -> None:
        data = [self.win.id, *values]
        self.target.send_event(event.ClientMessage(window=self.target, client_type=self.atom(name), data=(32, (data + [0] * 5)[:5])))
        self.d.flush()

    def move(self, x: int, y: int) -> None:
        xtest.fake_input(self.d, X.MotionNotify, x=x, y=y)
        self.d.sync()
        now = self.under()
        if (now and now.id) != (self.target and self.target.id):
            if self.target:
                self.say("XdndLeave")
            self.target, self.accepts = now, False
            if now:
                self.say("XdndEnter", 5 << 24 | (len(self.data) > 3), *(list(self.data) + [0, 0, 0])[:3])
        if self.target:
            self.say("XdndPosition", 0, x << 16 | y, X.CurrentTime, self.atom("XdndActionCopy"))
            self.answered = False
            self.listen(0.4, until=lambda: self.answered)
        self.listen(0.02)

    def listen(self, seconds: float, until=lambda: False) -> None:
        end = time.time() + seconds
        while time.time() < end and not until():
            if not self.d.pending_events():
                time.sleep(0.004)
                continue
            e = self.d.next_event()
            if e.type == X.SelectionRequest:
                if e.target in self.data:
                    e.requestor.change_property(e.property, e.target, 8, self.data[e.target])
                e.requestor.send_event(event.SelectionNotify(time=e.time, requestor=e.requestor, selection=e.selection, target=e.target, property=e.property if e.target in self.data else 0))
                self.d.flush()
            elif e.type == X.ClientMessage and e.client_type == self.atom("XdndStatus"):
                self.accepts, self.answered = bool(e.data[1][1] & 1), True
            elif e.type == X.ClientMessage and e.client_type == self.atom("XdndFinished"):
                self.finished = True

    def drop(self) -> bool:
        """Let the button go. Whether a window took it."""
        self.finished = False
        if self.target and self.accepts:
            self.say("XdndDrop", 0, X.CurrentTime)
            self.listen(0.1)
        xtest.fake_input(self.d, X.ButtonRelease, 1)
        self.d.sync()
        self.listen(1.2)
        self.target = None
        return self.finished
