"""Key names, combinations and character to keysym mapping."""

from collections.abc import Iterable
from importlib import import_module
from types import MappingProxyType
from typing import Protocol, cast

type Key = tuple[str, int]
type Combo = tuple[list[Key], Key]

KEYSYMS = MappingProxyType(
    {
        "BackSpace": 0xFF08,
        "Tab": 0xFF09,
        "Return": 0xFF0D,
        "Escape": 0xFF1B,
        "Delete": 0xFFFF,
        "Home": 0xFF50,
        "Left": 0xFF51,
        "Up": 0xFF52,
        "Right": 0xFF53,
        "Down": 0xFF54,
        "Page_Up": 0xFF55,
        "Page_Down": 0xFF56,
        "End": 0xFF57,
        "Insert": 0xFF63,
        "Menu": 0xFF67,
        "Print": 0xFF61,
        "Pause": 0xFF13,
        "Scroll_Lock": 0xFF14,
        "Caps_Lock": 0xFFE5,
        "Num_Lock": 0xFF7F,
        "KP_Enter": 0xFF8D,
        "space": 0x20,
        "Shift_L": 0xFFE1,
        "Shift_R": 0xFFE2,
        "Control_L": 0xFFE3,
        "Control_R": 0xFFE4,
        "Alt_L": 0xFFE9,
        "Alt_R": 0xFFEA,
        "Super_L": 0xFFEB,
        "Super_R": 0xFFEC,
        "Meta_L": 0xFFE7,
        "ISO_Level3_Shift": 0xFE03,
        "XF86AudioMute": 0x1008FF12,
        "XF86AudioLowerVolume": 0x1008FF11,
        "XF86AudioRaiseVolume": 0x1008FF13,
        "XF86AudioPlay": 0x1008FF14,
        "XF86AudioStop": 0x1008FF15,
        "XF86AudioPrev": 0x1008FF16,
        "XF86AudioNext": 0x1008FF17,
        "XF86MonBrightnessUp": 0x1008FF02,
        "XF86MonBrightnessDown": 0x1008FF03,
        **{f"F{i}": 0xFFBE + i - 1 for i in range(1, 25)},
    }
)

# Friendly aliases (lower-case) -> canonical keysym name.
ALIASES = MappingProxyType(
    {
        "enter": "Return",
        "return": "Return",
        "ret": "Return",
        "esc": "Escape",
        "escape": "Escape",
        "tab": "Tab",
        "space": "space",
        "spacebar": "space",
        "backspace": "BackSpace",
        "bksp": "BackSpace",
        "delete": "Delete",
        "del": "Delete",
        "canc": "Delete",
        "insert": "Insert",
        "ins": "Insert",
        "home": "Home",
        "end": "End",
        "pageup": "Page_Up",
        "pgup": "Page_Up",
        "page_up": "Page_Up",
        "pagedown": "Page_Down",
        "pgdn": "Page_Down",
        "pgdown": "Page_Down",
        "page_down": "Page_Down",
        "up": "Up",
        "down": "Down",
        "left": "Left",
        "right": "Right",
        "arrowup": "Up",
        "arrowdown": "Down",
        "arrowleft": "Left",
        "arrowright": "Right",
        "ctrl": "Control_L",
        "control": "Control_L",
        "rctrl": "Control_R",
        "shift": "Shift_L",
        "rshift": "Shift_R",
        "alt": "Alt_L",
        "option": "Alt_L",
        "ralt": "Alt_R",
        "altgr": "ISO_Level3_Shift",
        "super": "Super_L",
        "win": "Super_L",
        "windows": "Super_L",
        "meta": "Super_L",
        "cmd": "Super_L",
        "command": "Super_L",
        "menu": "Menu",
        "print": "Print",
        "printscreen": "Print",
        "prtsc": "Print",
        "pause": "Pause",
        "capslock": "Caps_Lock",
        "numlock": "Num_Lock",
        "scrolllock": "Scroll_Lock",
        "volumeup": "XF86AudioRaiseVolume",
        "volumedown": "XF86AudioLowerVolume",
        "mute": "XF86AudioMute",
        "playpause": "XF86AudioPlay",
        "play": "XF86AudioPlay",
        "medianext": "XF86AudioNext",
        "mediaprev": "XF86AudioPrev",
        "brightnessup": "XF86MonBrightnessUp",
        "brightnessdown": "XF86MonBrightnessDown",
        "plus": "plus",
        "minus": "minus",
    }
)
MODIFIERS = frozenset(
    {
        "Control_L",
        "Control_R",
        "Shift_L",
        "Shift_R",
        "Alt_L",
        "Alt_R",
        "Super_L",
        "Super_R",
        "Meta_L",
        "ISO_Level3_Shift",
    }
)
NAMED_CHARS = MappingProxyType(
    {
        "plus": "+",
        "minus": "-",
        "comma": ",",
        "period": ".",
        "slash": "/",
        "backslash": "\\",
        "semicolon": ";",
        "equal": "=",
        "apostrophe": "'",
        "grave": "`",
        "less": "<",
        "greater": ">",
    }
)

BUTTONS = MappingProxyType({"left": 272, "right": 273, "middle": 274, "back": 275, "forward": 276})


class KeyvalLibrary(Protocol):
    """The two Gdk functions used by the mapping."""

    def unicode_to_keyval(self, codepoint: int) -> int:
        """Convert a Unicode codepoint to a keysym."""
        ...

    def keyval_from_name(self, name: str) -> int:
        """Look up a named keysym."""
        ...


def keyval_library() -> KeyvalLibrary | None:
    """Use Gdk when installed, without loading it on import."""
    try:
        gi = import_module("gi")
        gi.require_version("Gdk", "4.0")
        return cast(KeyvalLibrary, import_module("gi.repository.Gdk"))
    except Exception:
        return None


class KeyError_(ValueError):
    """Invalid key name or combination."""


def char_keysym(ch: str) -> int:
    """Keysym for one character, using the legacy keysyms that XKB layouts actually contain."""
    if ch in ("\n", "\r"):
        return KEYSYMS["Return"]
    if ch == "\t":
        return KEYSYMS["Tab"]
    cp = ord(ch)
    if 0x20 <= cp <= 0x7E or 0xA0 <= cp <= 0xFF:
        return cp
    library = keyval_library()
    if library is not None:
        return library.unicode_to_keyval(cp)
    return 0x01000000 | cp


def name_keysym(name: str) -> Key:
    """Resolve one key token ('ctrl', 'F5', 'a', 'è', 'Page_Down', 'XF86Calculator') to (canonical, keysym)."""
    tok = name.strip()
    if not tok:
        raise KeyError_("empty key name")
    if len(tok) == 1:
        return tok, char_keysym(tok)
    low = tok.lower()
    canon = ALIASES.get(low)
    if canon is None:
        if tok in KEYSYMS:
            canon = tok
        elif low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
            canon = "F" + low[1:]
    if canon is not None and canon in NAMED_CHARS:
        return canon, char_keysym(NAMED_CHARS[canon])
    if canon is not None and canon in KEYSYMS:
        return canon, KEYSYMS[canon]
    if low in NAMED_CHARS:
        return low, char_keysym(NAMED_CHARS[low])
    library = keyval_library()
    if library is not None:
        for cand in (tok, tok.capitalize(), low):
            kv = library.keyval_from_name(cand)
            if kv and kv != 0xFFFFFF:
                return cand, kv
    raise KeyError_(
        f"unknown key name: {name!r} (examples: ctrl, shift, alt, super, enter, esc, tab, "
        "backspace, delete, up, pageup, F5, a, or any X keysym name)"
    )


def parse_combo(combo: str) -> Combo:
    """Parse a combination into modifiers and its final key."""
    text = combo.strip()
    if not text:
        raise KeyError_("empty key combo")
    if text == "+":
        parts = ["+"]
    else:
        parts = text.replace("++", "+plus").split("+")
        if any(p.strip() == "" for p in parts):
            raise KeyError_(f"malformed key combo: {combo!r}")
    resolved = [name_keysym(p) for p in parts]
    mods = resolved[:-1]
    for name, unused_keysym in mods:
        if name not in MODIFIERS:
            raise KeyError_(
                f"{name!r} in {combo!r} is not a modifier; only the last key of a combo may be a "
                "non-modifier (send separate keys separated by spaces)"
            )
    last = resolved[-1]
    if mods and len(parts[-1].strip()) == 1 and parts[-1].strip().isalpha():
        # ctrl+C means the C key, not ctrl+shift+c: shortcuts are layout positions, add shift explicitly.
        ch = parts[-1].strip().lower()
        last = (ch, char_keysym(ch))
    return mods, last


def parse_sequence(keys: str | Iterable[object]) -> list[Combo]:
    """Parse space-separated or individually supplied combinations."""
    items = keys.split() if isinstance(keys, str) else [str(k) for k in keys]
    if not items:
        raise KeyError_("no keys given")
    return [parse_combo(k) for k in items]
