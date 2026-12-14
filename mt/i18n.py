"""Minimal i18n: a string catalog per language with a persisted setting.

English is the source language — ``tr()`` returns the input verbatim for
``en`` (so default behaviour and all existing tests are unchanged). The
language choice is stored in settings.json ("language") and can be switched
at runtime from the Settings dialog.
"""

from .engine import settings

# Language codes we ship catalogs for. "en" is intentionally empty: it is the
# source language, so every string translates to itself.
_CATALOG = {
    "en": {},
    "es": {
        "Add URLs": "Añadir URLs", "Pause All": "Pausar todo",
        "Resume All": "Reanudar todo", "History": "Historial",
        "Settings": "Ajustes", "Pause": "Pausar", "Resume": "Reanudar",
        "Cancel": "Cancelar", "Delete": "Eliminar", "Connections": "Conexiones",
        "Download with MTD": "Descargar con MTD",
        "Global bandwidth limit": "Límite de ancho de banda global",
        "Theme": "Tema", "Light": "Claro", "Dark": "Oscuro",
        "Contrast": "Alto contraste", "Language": "Idioma",
    },
    "fr": {
        "Add URLs": "Ajouter des URL", "Pause All": "Tout mettre en pause",
        "Resume All": "Tout reprendre", "History": "Historique",
        "Settings": "Réglages", "Pause": "Pause", "Resume": "Reprendre",
        "Cancel": "Annuler", "Delete": "Supprimer",
        "Connections": "Connexions", "Download with MTD": "Télécharger avec MTD",
        "Global bandwidth limit": "Limite de bande passante globale",
        "Theme": "Thème", "Light": "Clair", "Dark": "Sombre",
        "Contrast": "Contraste élevé", "Language": "Langue",
    },
    "de": {
        "Add URLs": "URLs hinzufügen", "Pause All": "Alle pausieren",
        "Resume All": "Alle fortsetzen", "History": "Verlauf",
        "Settings": "Einstellungen", "Pause": "Pause", "Resume": "Fortsetzen",
        "Cancel": "Abbrechen", "Delete": "Löschen",
        "Connections": "Verbindungen", "Download with MTD": "Mit MTD laden",
        "Global bandwidth limit": "Globales Datenvolumen-Limit",
        "Theme": "Design", "Light": "Hell", "Dark": "Dunkel",
        "Contrast": "Hoher Kontrast", "Language": "Sprache",
    },
    "ar": {
        "Add URLs": "إضافة روابط", "Pause All": "إيقاف الكل",
        "Resume All": "استئناف الكل", "History": "السجل",
        "Settings": "الإعدادات", "Pause": "إيقاف", "Resume": "استئناف",
        "Cancel": "إلغاء", "Delete": "حذف", "Connections": "الاتصالات",
        "Download with MTD": "تنزيل عبر MTD",
        "Global bandwidth limit": "الحد الأقصى للنطاق الترددي العام",
        "Theme": "السمة", "Light": "فاتح", "Dark": "داكن",
        "Contrast": "تباين عالٍ", "Language": "اللغة",
    },
}

_LANG_KEY = "language"
_STATE = {"lang": None}     # in-memory current language (live switch)


def _init():
    if _STATE["lang"] is None:
        lang = settings.get(_LANG_KEY, "en")
        _STATE["lang"] = lang if lang in _CATALOG else "en"


def languages():
    """Available language codes (English first)."""
    return ["en"] + [c for c in _CATALOG if c != "en"]


def current():
    _init()
    return _STATE["lang"] if _STATE["lang"] in _CATALOG else "en"


def set_language(code, persist=True):
    """Switch the live language (in-memory); optionally persist to settings."""
    code = code if code in _CATALOG else "en"
    _STATE["lang"] = code
    if persist:
        settings.set_many({_LANG_KEY: code})
    return code


def tr(s):
    """Translate a source (English) string into the current language.
    Unknown strings fall back to the source, so missing translations never
    crash the UI or leave blanks."""
    lang = current()
    if lang == "en":
        return s
    return _CATALOG.get(lang, {}).get(s, s)


def native_names():
    """Display names for the language picker (in their own language)."""
    names = {"en": "English", "es": "Español", "fr": "Français",
             "de": "Deutsch", "ar": "العربية"}
    return names


def apply(root):
    """No-op hook for the future; kept so the app can call a single entry
    point. (Widget text is translated at creation via tr().)"""
    return root
