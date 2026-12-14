"""App themes (light / dark / high-contrast) + per-category row colours.

Pure ttk style reconfiguration — no external assets. ``apply()`` restyles
an existing window; the category colours are applied as Treeview tags so
each row's Name cell is tinted by its file type.
"""

THEMES = ("light", "dark", "contrast")
_ORIG_THEME = None     # the ttk theme the app started with ("light" restores it)


def _palette(name):
    return {
        "light": {
            "bg": "#f0f0f0", "fg": "#1e1e1e", "tree_bg": "#ffffff",
            "tree_fg": "#1e1e1e", "sel_bg": "#cfe4ff", "heading_bg": "#e4e4e4",
            "entry_bg": "#ffffff",
            "cat": None,   # light: no category tinting
        },
        "dark": {
            "bg": "#1e1e1e", "fg": "#d4d4d4", "tree_bg": "#252526",
            "tree_fg": "#d4d4d4", "sel_bg": "#37373d", "heading_bg": "#333333",
            "entry_bg": "#2d2d2d",
            "cat": {"documents": "#e8bf6a", "music": "#c792ea",
                    "video": "#7aa2f7", "pictures": "#9ece6c",
                    "other": "#d4d4d4"},
        },
        "contrast": {
            "bg": "#000000", "fg": "#ffffff", "tree_bg": "#000000",
            "tree_fg": "#ffff00", "sel_bg": "#0000ff", "heading_bg": "#1c1c1c",
            "entry_bg": "#101010",
            "cat": {"documents": "#ffff00", "music": "#ff80ff",
                    "video": "#80c0ff", "pictures": "#80ff80",
                    "other": "#ffffff"},
        },
    }[name]


def apply(name, root, tree=None):
    """Restyle *root* (and its widgets) with *name*; returns the palette.

    Call with ``tree=None`` before widgets exist (just sets the ttk theme +
    root colour), and again with the Treeview to tint category rows.
    """
    global _ORIG_THEME
    from tkinter import ttk
    name = name if name in THEMES else "light"
    p = _palette(name)
    style = ttk.Style(root)
    if _ORIG_THEME is None:
        try:
            _ORIG_THEME = style.theme_use()
        except Exception:
            _ORIG_THEME = "default"
    # light restores the system theme; dark/contrast use a theme that
    # tolerates colour overrides
    if name == "light":
        try:
            style.theme_use(_ORIG_THEME)
        except Exception:
            pass
    else:
        for cand in ("clam", "default", "alt"):
            try:
                style.theme_use(cand)
                break
            except Exception:
                continue

    if p["bg"]:
        root.configure(bg=p["bg"])
    for w in root.winfo_children():
        try:
            if p["bg"]:
                w.configure(bg=p["bg"])
        except Exception:
            pass

    if p["tree_bg"]:
        style.configure("Treeview", background=p["tree_bg"],
                        foreground=p["tree_fg"],
                        fieldbackground=p["tree_bg"])
        style.map("Treeview", background=[("selected", p["sel_bg"])])
        style.configure("Treeview.Heading", background=p["heading_bg"],
                        foreground=p["fg"] or "black")
    else:
        # light theme: let the OS theme decide, just clear dark overrides
        style.configure("Treeview")
        style.configure("Treeview.Heading")

    for wname in ("TButton", "TEntry", "TCheckbutton", "TRadiobutton",
                  "TLabelframe", "TLabelframe.Label", "TFrame", "TLabel",
                  "TNotebook.Tab"):
        try:
            cfg = {}
            if p["fg"]:
                cfg["foreground"] = p["fg"]
            if p["entry_bg"] and wname in ("TEntry",):
                cfg["fieldbackground"] = p["entry_bg"]
                style.map("TEntry", fieldbackground=[("disabled", p["entry_bg"])])
            if p["bg"]:
                cfg["background"] = p["bg"]
            if cfg:
                style.configure(wname, **cfg)
        except Exception:
            pass

    # per-category Name-column tints (dark / contrast only; clear for light)
    if tree is not None:
        if p["cat"]:
            for cat, color in p["cat"].items():
                tree.tag_configure("cat_" + cat, foreground=color)
        else:
            for cat in ("documents", "music", "video", "pictures", "other"):
                tree.tag_configure("cat_" + cat, foreground="")
    return p


def category_tag(name):
    """Treeview tag for a filename, e.g. 'cat_video' -> None if untinted."""
    from ..engine import categories
    return "cat_" + categories.category_of(name)
