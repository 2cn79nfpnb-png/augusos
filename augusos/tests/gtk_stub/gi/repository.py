# -*- coding: utf-8 -*-
"""Minimal headless GTK/Gdk/GLib/Pango stub for Augus Breathe tests (no real rendering)."""
import types


class _Sym:
    def __init__(self, name): self.name = name
    def __hash__(self): return hash(self.name)
    def __eq__(self, o): return isinstance(o, _Sym) and o.name == self.name
    def __repr__(self): return self.name
    def __bool__(self): return True


class _EnumMeta(type):
    def __getattr__(cls, name):
        if name.startswith('__'): raise AttributeError(name)
        val = _Sym(name); setattr(cls, name, val); return val


class _Enum(metaclass=_EnumMeta):
    pass


class _StyleContext:
    def __init__(self): self.classes = set()
    def add_class(self, c): self.classes.add(c)
    def remove_class(self, c): self.classes.discard(c)
    def has_class(self, c): return c in self.classes
    def __getattr__(self, name): return lambda *a, **k: None


class _Widget:
    def __init__(self, *args, **kwargs):
        self._children = []; self._signals = {}; self._css = _StyleContext(); self._props = dict(kwargs); self._visible = True
        for k, v in kwargs.items(): setattr(self, k, v)
    def connect(self, sig, cb, *a, **k):
        self._signals.setdefault(sig, []).append(cb); return len(self._signals[sig])
    def disconnect(self, *a, **k): pass
    def emit(self, sig, *args):
        for cb in list(self._signals.get(sig, [])): cb(self, *args)
    def get_style_context(self): return self._css
    def show_all(self): self._visible = True; [c.show_all() for c in self._children if hasattr(c, 'show_all')]
    def show(self): self._visible = True
    def hide(self): self._visible = False
    def destroy(self):
        if getattr(self, '_parent', None) and self in getattr(self._parent, '_children', []): self._parent._children.remove(self)
        self._children = []
    def add(self, child): self._children.append(child); child._parent = self
    def remove(self, child):
        if child in self._children: self._children.remove(child)
    def pack_start(self, child, expand=False, fill=False, padding=0): self._children.append(child); child._parent = self
    def pack_end(self, child, expand=False, fill=False, padding=0): self._children.append(child); child._parent = self
    def get_children(self): return list(self._children)
    def set_sensitive(self, v): self._sensitive = bool(v)
    def get_sensitive(self): return getattr(self, '_sensitive', True)
    def __getattr__(self, name):
        if name.startswith('_') and not name.startswith('__'): raise AttributeError(name)
        if name.startswith('__'): raise AttributeError(name)
        return lambda *a, **k: None


class Window(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self.title = k.get('title', ''); self._size = (800, 600)
    def set_default_size(self, w, h): self._size = (w, h)
    def get_size(self): return self._size
    def set_title(self, t): self.title = t
    def get_title(self): return self.title
    def close(self): self.emit('destroy')


class Box(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self.orientation = k.get('orientation'); self.spacing = k.get('spacing', 0)


class Label(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self.text = k.get('label', k.get('text', '')) or ''; self.xalign = k.get('xalign', 0.5)
    def set_text(self, t): self.text = '' if t is None else str(t)
    def get_text(self): return self.text
    def set_markup(self, t): self.text = str(t)


class Button(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self.label = k.get('label', ''); self.active = bool(k.get('active', False))
    def set_label(self, l): self.label = str(l)
    def get_label(self): return self.label
    def clicked(self): self.emit('clicked')
    def set_active(self, v):
        self.active = bool(v)
        for cb in list(self._signals.get('toggled', [])): cb(self)
    def get_active(self): return self.active
    @classmethod
    def new_with_label(cls, label=''): return cls(label=label)


class ToggleButton(Button): pass
class CheckButton(Button): pass
class RadioButton(Button): pass


class Entry(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self._text = k.get('text', '') or ''; self.placeholder = ''
    def set_text(self, t): self._text = '' if t is None else str(t)
    def get_text(self): return self._text
    def set_placeholder_text(self, t): self.placeholder = t


class Image(_Widget):
    @classmethod
    def new_from_icon_name(cls, *a, **k): return cls()
    @classmethod
    def new_from_file(cls, *a, **k): return cls()


class Switch(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self.active = bool(k.get('active', False))
    def set_active(self, v):
        self.active = bool(v)
        for cb in list(self._signals.get('state-set', [])): cb(self, self.active)
    def get_active(self): return self.active


class ComboBoxText(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self._items = []; self._active = 0
    def append(self, ident, text=None): self._items.append((ident, text if text is not None else ident))
    def append_text(self, text): self._items.append((text, text))
    def remove_all(self): self._items = []
    def set_active(self, idx):
        self._active = idx
        for cb in list(self._signals.get('changed', [])): cb(self)
    def get_active(self): return self._active
    def get_active_id(self): return self._items[self._active][0] if 0 <= self._active < len(self._items) else None
    def get_active_text(self): return self._items[self._active][1] if 0 <= self._active < len(self._items) else None


class Scale(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self.value = k.get('value', 0.0)
    def set_value(self, v):
        self.value = float(v)
        for cb in list(self._signals.get('value-changed', [])): cb(self)
    def get_value(self): return self.value


class TextBuffer:
    def __init__(self, text=''): self._text = text; self._marks = set()
    def set_text(self, t): self._text = str(t)
    def get_text(self, *a, **k): return self._text
    def get_end_iter(self): return len(self._text)
    def get_start_iter(self): return 0
    def insert(self, where, text, *a, **k): self._text += str(text)
    def create_mark(self, *a, **k):
        m = object(); self._marks.add(m); return m
    def delete_mark(self, mark): self._marks.discard(mark)


class TextView(_Widget):
    def __init__(self, *a, **k): super().__init__(*a, **k); self._buffer = TextBuffer()
    def get_buffer(self): return self._buffer
    def scroll_mark_onscreen(self, *a, **k): pass


class Grid(_Widget):
    def attach(self, child, *a, **k): self._children.append(child); child._parent = self


class _GenericWidget(_Widget):
    pass


class _Module(types.ModuleType):
    def __init__(self, name): super().__init__(name); self._cache = {}
    def __getattr__(self, name):
        if name.startswith('__'): raise AttributeError(name)
        if name in self._cache: return self._cache[name]
        if name in _PROVIDED: val = _PROVIDED[name]
        elif name in _ENUMS: val = type(name, (_Enum,), {})
        elif name.endswith('Provider'):
            val = type(name, (), {'__init__': lambda self: None, 'load_from_data': lambda self, *a, **k: None, 'load_from_path': lambda self, *a, **k: None})
        else:
            val = type(name, (_GenericWidget,), {})
        self._cache[name] = val; return val
    def __setattr__(self, name, value): object.__setattr__(self, name, value)


class _Screen:
    @staticmethod
    def get_default(): return _Screen()
    def get_width(self): return 1920
    def get_height(self): return 1080


class _StyleContextStatic:
    @staticmethod
    def add_provider_for_screen(*a, **k): return None
    @staticmethod
    def new(): return _StyleContext()


class _Pixbuf:
    @classmethod
    def new_from_file_at_scale(cls, *a, **k): return cls()


_ENUMS = {'Orientation', 'PolicyType', 'WindowPosition', 'Align', 'Justification', 'EllipsizeMode',
          'ShadowType', 'ReliefStyle', 'SortType', 'SelectionMode', 'ButtonsType', 'MessageType',
          'ResponseType', 'IconSize', 'WrapMode', 'WindowType', 'InputPurpose', 'CornerType'}
_PROVIDED = {
    'Window': Window, 'Box': Box, 'Label': Label, 'Button': Button, 'ToggleButton': ToggleButton,
    'CheckButton': CheckButton, 'RadioButton': RadioButton, 'Entry': Entry, 'ScrolledWindow': _GenericWidget,
    'Image': Image, 'Switch': Switch, 'ComboBoxText': ComboBoxText, 'Scale': Scale, 'TextView': TextView,
    'TextBuffer': TextBuffer, 'StyleContext': _StyleContextStatic, 'Screen': _Screen, 'Pixbuf': _Pixbuf,
    'Grid': Grid, 'main_quit': lambda: None, 'main': lambda: None, 'main_iteration': lambda: False,
    'STYLE_PROVIDER_PRIORITY_APPLICATION': _Sym('STYLE_PROVIDER_PRIORITY_APPLICATION'),
    'STYLE_PROVIDER_PRIORITY_USER': _Sym('STYLE_PROVIDER_PRIORITY_USER'),
    'STYLE_PROVIDER_PRIORITY_HIGH': _Sym('STYLE_PROVIDER_PRIORITY_HIGH'),
}
Gtk = _Module('gi.repository.Gtk'); Gdk = _Module('gi.repository.Gdk'); Gdk.Screen = _Screen
GdkPixbuf = _Module('gi.repository.GdkPixbuf'); GdkPixbuf.Pixbuf = _Pixbuf
GLib = _Module('gi.repository.GLib')
for _n, _f in (('idle_add', lambda fn, *a, **k: 0), ('timeout_add', lambda ms, fn, *a, **k: 0),
               ('timeout_add_seconds', lambda s, fn, *a, **k: 0), ('source_remove', lambda i: None),
               ('markup_escape_text', lambda t: str(t).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')),
               ('get_user_data_dir', lambda: '/tmp'), ('get_home_dir', lambda: '/tmp')):
    setattr(GLib, _n, _f)
Pango = _Module('gi.repository.Pango'); Gio = _Module('gi.repository.Gio'); GObject = _Module('gi.repository.GObject')
