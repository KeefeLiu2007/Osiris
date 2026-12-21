"""
The floating atom and the subtitles, drawn with the Mac's own windows (AppKit).

Tk (the toolkit the rest of Osiris uses) can't make a window truly see-through
on newer Macs: the empty parts come out black. Real Mac windows can, so the
atom and the subtitles are drawn here, straight onto the desktop, with nothing
behind them. Only used on a Mac; elsewhere Osiris falls back to Tk.
"""

import math

import objc
from AppKit import (
    NSMenu, NSMenuItem, NSObject, NSStatusBar,
    NSFontAttributeName, NSForegroundColorAttributeName, NSParagraphStyleAttributeName, NSShadowAttributeName,
    NSAttributedString, NSBezierPath, NSColor, NSEvent, NSFont, NSMakeRect, NSMakeSize,
    NSMutableParagraphStyle, NSScreen, NSShadow, NSView, NSWindow,
)

try:
    from AppKit import NSTextAlignmentCenter as CENTER
except ImportError:
    CENTER = 2
try:
    from AppKit import NSFontWeightSemibold as SEMIBOLD, NSFontWeightRegular as REGULAR
except ImportError:
    SEMIBOLD = REGULAR = None

BORDERLESS = 0
BUFFERED = 2
LEVEL = 25                       # the "status" level, above normal windows
ALL_SPACES = (1 << 0) | (1 << 4) | (1 << 8)  # every desktop, stays put, works over full-screen apps
LEFT_UP, DRAG_MASK = 2, (1 << 6) | (1 << 2)  # mouse up event / dragged+up mask
LINE_FRAGMENT = 1                # NSStringDrawingUsesLineFragmentOrigin


def _rgb(hexstr):
    h = hexstr.lstrip("#")
    try:
        return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return (1.0, 1.0, 1.0)


def _mix(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def _ns(rgb, alpha=1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(rgb[0], rgb[1], rgb[2], alpha)


def _disc(x, y, r, colour):
    colour.setFill()
    NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - r, y - r, 2 * r, 2 * r)).fill()


def _clear_window(x, y, w, h, clicks):
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(x, y, w, h), BORDERLESS, BUFFERED, False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)
    win.setLevel_(LEVEL)
    win.setCollectionBehavior_(ALL_SPACES)
    win.setReleasedWhenClosed_(False)
    win.setIgnoresMouseEvents_(not clicks)
    return win


# ---------------------------------------------------------------------------
# The atom
# ---------------------------------------------------------------------------

def draw_atom(m, bounds):
    """A glowing nucleus with three electrons racing around tilted orbits.
    m: the Overlay (colour, spin, pulse)."""
    w, h = bounds.size.width, bounds.size.height
    x, y = w / 2, h / 2
    R = m.atom_size / 2
    col = m.colour
    a, b = R * 0.98, R * 0.36
    steps = 48
    for k in range(3):
        tilt = math.pi / 3 * k + 0.35
        ct, st = math.cos(tilt), math.sin(tilt)

        def point(angle):
            ex, ey = a * math.cos(angle), b * math.sin(angle)
            return x + ex * ct - ey * st, y + ex * st + ey * ct

        path = NSBezierPath.bezierPath()
        path.moveToPoint_(point(0))
        for i in range(1, steps + 1):
            path.lineToPoint_(point(2 * math.pi * i / steps))
        path.closePath()
        path.setLineJoinStyle_(1)
        # A soft glow, then the orbit line itself.
        _ns(col, 0.16).setStroke()
        path.setLineWidth_(6)
        path.stroke()
        _ns(col, 0.95).setStroke()
        path.setLineWidth_(2)
        path.stroke()

        # The electron, with a short fading tail.
        ang = m.spin * (1 + 0.15 * k) + k * 2.1
        for j in range(5, 0, -1):
            tx, ty = point(ang - j * 0.12)
            _disc(tx, ty, 1.2 + 0.3 * (5 - j), _ns(col, 0.15 * (6 - j)))
        ex, ey = point(ang)
        _disc(ex, ey, 7, _ns(col, 0.25))
        _disc(ex, ey, 5, _ns(col))
        _disc(ex, ey, 3, _ns(_mix(col, (1, 1, 1), 0.6)))

    # Glowing nucleus in the middle.
    glow = R * (0.2 + 0.06 * m.pulse)
    for i in range(5, 0, -1):
        _disc(x, y, glow + i * 2.2, _ns(col, 0.07 + (5 - i) * 0.03))
    core = R * 0.2
    _disc(x, y, core, _ns(col))
    hi = core * 0.45
    _disc(x - core * 0.3, y + core * 0.3, hi, _ns(_mix(col, (1, 1, 1), 0.5)))


class AtomView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(AtomView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.overlay = None
        return self

    def isOpaque(self):
        return False

    def acceptsFirstMouse_(self, event):
        return True

    def drawRect_(self, rect):
        if self.overlay is not None:
            draw_atom(self.overlay, self.bounds())

    def mouseDown_(self, event):
        # Follow the mouse ourselves until it's let go: a drag moves the atom, a click calls back.
        win = self.window()
        start = NSEvent.mouseLocation()
        origin = win.frame().origin
        moved = False
        while True:
            e = win.nextEventMatchingMask_(DRAG_MASK)
            loc = NSEvent.mouseLocation()
            dx, dy = loc.x - start.x, loc.y - start.y
            if abs(dx) > 4 or abs(dy) > 4:
                moved = True
            if moved:
                win.setFrameOrigin_((origin.x + dx, origin.y + dy))
            if e is None or e.type() == LEFT_UP:
                break
        if not moved and self.overlay is not None and self.overlay.on_click:
            self.overlay.on_click()


# ---------------------------------------------------------------------------
# The subtitles
# ---------------------------------------------------------------------------

class SubsView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(SubsView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.lines = []        # (attributed string, height)
        self.box = None        # background colour, or None
        self.pad = 14
        return self

    def isOpaque(self):
        return False

    def drawRect_(self, rect):
        bounds = self.bounds()
        w, h = bounds.size.width, bounds.size.height
        if self.box is not None:
            self.box.setFill()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, 18, 18).fill()
        y = h - self.pad
        for text, height in self.lines:
            y -= height
            text.drawWithRect_options_(NSMakeRect(self.pad, y, w - 2 * self.pad, height), LINE_FRAGMENT)
            y -= 4


def _font(size, bold):
    if SEMIBOLD is not None:
        return NSFont.systemFontOfSize_weight_(size, SEMIBOLD if bold else REGULAR)
    return NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size)


class Overlay:
    def __init__(self, atom_size, on_click, look, theme):
        self.atom_size = atom_size
        self.on_click = on_click
        self.colour = _rgb(theme["states"]["idle"])
        self.spin = 0.0
        self.pulse = 0.0
        self.look = look
        self.theme = theme
        self.max_width = int(look.get("subtitle_width", 900))

        frame = NSScreen.mainScreen().visibleFrame()
        size = atom_size + 36
        self.atom_win = _clear_window(frame.origin.x + frame.size.width - size - 16,
                                      frame.origin.y + frame.size.height - size - 10, size, size, clicks=True)
        self.atom_view = AtomView.alloc().initWithFrame_(NSMakeRect(0, 0, size, size))
        self.atom_view.overlay = self
        self.atom_win.setContentView_(self.atom_view)

        self.subs_win = _clear_window(0, 0, 10, 10, clicks=False)
        self.subs_view = SubsView.alloc().initWithFrame_(NSMakeRect(0, 0, 10, 10))
        self.subs_win.setContentView_(self.subs_view)

        fg = _rgb(theme["fg"])
        light_text = sum(fg) > 1.5
        self.shadow = None
        if look.get("subtitle_shadow", True):
            self.shadow = NSShadow.alloc().init()
            self.shadow.setShadowColor_(_ns((0, 0, 0) if light_text else (1, 1, 1), 0.9))
            self.shadow.setShadowBlurRadius_(4)
            self.shadow.setShadowOffset_(NSMakeSize(0, -1))
        if look.get("subtitle_background", False):
            self.subs_view.box = _ns(_rgb(theme["panel"]), 0.7)

    # -- atom --------------------------------------------------------------------

    def show_atom(self):
        self.atom_win.orderFrontRegardless()

    def hide(self):
        self.atom_win.orderOut_(None)
        self.subs_win.orderOut_(None)

    def draw(self, colour, spin, pulse):
        self.colour, self.spin, self.pulse = _rgb(colour), spin, pulse
        if self.atom_win.isVisible():
            self.atom_view.setNeedsDisplay_(True)
            self.atom_view.displayIfNeeded()

    def atom_screen_box(self):
        """(left, top, right, bottom) of the atom in Tk-style screen coordinates."""
        f = self.atom_win.frame()
        screen_h = NSScreen.screens()[0].frame().size.height
        return (f.origin.x, screen_h - f.origin.y - f.size.height,
                f.origin.x + f.size.width, screen_h - f.origin.y)

    # -- subtitles ---------------------------------------------------------------

    def _string(self, text, colour, size, bold, width):
        para = NSMutableParagraphStyle.alloc().init()
        para.setAlignment_(CENTER)
        attrs = {NSFontAttributeName: _font(size, bold), NSForegroundColorAttributeName: _ns(_rgb(colour)),
                 NSParagraphStyleAttributeName: para}
        if self.shadow is not None:
            attrs[NSShadowAttributeName] = self.shadow
        s = NSAttributedString.alloc().initWithString_attributes_(text, attrs)
        r = s.boundingRectWithSize_options_(NSMakeSize(width, 100000), LINE_FRAGMENT)
        return s, math.ceil(r.size.height) + 2

    def set_subtitles(self, heard, answer, bottom_gap=40):
        """Show the lines at the bottom of the screen. Returns the top of the
        subtitles (Tk-style screen coordinates), or None if nothing is shown."""
        if not heard and not answer:
            self.subs_win.orderOut_(None)
            return None
        frame = NSScreen.mainScreen().visibleFrame()
        width = min(self.max_width, int(frame.size.width * 0.8))
        pad = self.subs_view.pad
        inner = width - 2 * pad
        lines = []
        if heard:
            lines.append(self._string(heard, self.theme["dim"], 15, False, inner))
        if answer:
            lines.append(self._string(answer, self.theme["fg"], int(self.look.get("subtitle_size", 20)), True, inner))
        height = sum(h for _, h in lines) + 4 * (len(lines) - 1) + 2 * pad
        self.subs_view.lines = lines
        x = frame.origin.x + (frame.size.width - width) / 2
        y = frame.origin.y + bottom_gap
        self.subs_win.setFrame_display_(NSMakeRect(x, y, width, height), True)
        self.subs_view.setNeedsDisplay_(True)
        self.subs_win.orderFrontRegardless()
        screen_h = NSScreen.screens()[0].frame().size.height
        return int(screen_h - y - height)


# ---------------------------------------------------------------------------
# The menu bar item
# ---------------------------------------------------------------------------

class _MenuTarget(NSObject):
    @objc.IBAction
    def quitOsiris_(self, sender):
        if self.callback:
            self.callback()


def add_menu_bar_item(name, on_quit):
    """An atom in the menu bar (top right of the screen) with "Quit <name>".
    Returns objects that must be kept, or the item disappears."""
    item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)  # -1 = as wide as needed
    item.button().setTitle_("⚛")
    item.button().setToolTip_(name)
    target = _MenuTarget.alloc().init()
    target.callback = on_quit
    menu = NSMenu.alloc().init()
    quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(f"Quit {name}", "quitOsiris:", "q")
    quit_item.setTarget_(target)
    menu.addItem_(quit_item)
    item.setMenu_(menu)
    return item, target, menu
