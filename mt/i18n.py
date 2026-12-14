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
    "auto": {},   # sentinel: follows the OS locale (see _detect)
    "es": {
        "Add URLs": "Añadir URLs", "Pause All": "Pausar todo",
        "Resume All": "Reanudar todo", "History": "Historial",
        "Settings": "Ajustes", "Changelog": "Registro de cambios", "Pause": "Pausar", "Resume": "Reanudar",
        "Cancel": "Cancelar", "Delete": "Eliminar", "Connections": "Conexiones",
        "Download with MTD": "Descargar con MTD",
        "Global bandwidth limit": "Límite de ancho de banda global",
        "Theme": "Tema", "Light": "Claro", "Dark": "Oscuro",
        "Contrast": "Alto contraste", "Language": "Idioma",
        "Grab site": "Capturar sitio", "List": "Lista",
        "Add all": "Añadir todo", "Depth": "Profundidad", "Limit": "Límite",
        "Profile": "Perfil", "Save folder profiles": "Perfiles de carpeta",
        "Grab media stream": "Capturar flujo multimedia",
        "Close": "Cerrar", "Search": "Buscar", "Retry": "Reintentar",
        "Clear": "Limpiar",
    },
    "fr": {
        "Add URLs": "Ajouter des URL", "Pause All": "Tout mettre en pause",
        "Resume All": "Tout reprendre", "History": "Historique",
        "Settings": "Réglages", "Changelog": "Journal des modifications", "Pause": "Pause", "Resume": "Reprendre",
        "Cancel": "Annuler", "Delete": "Supprimer",
        "Connections": "Connexions", "Download with MTD": "Télécharger avec MTD",
        "Global bandwidth limit": "Limite de bande passante globale",
        "Theme": "Thème", "Light": "Clair", "Dark": "Sombre",
        "Contrast": "Contraste élevé", "Language": "Langue",
        "Grab site": "Capturer le site", "List": "Liste",
        "Add all": "Tout ajouter", "Depth": "Profondeur", "Limit": "Limite",
        "Profile": "Profil", "Save folder profiles": "Profils de dossiers",
        "Grab media stream": "Capturer un flux média",
        "Close": "Fermer", "Search": "Rechercher", "Retry": "Réessayer",
        "Clear": "Effacer",
    },
    "de": {
        "Add URLs": "URLs hinzufügen", "Pause All": "Alle pausieren",
        "Resume All": "Alle fortsetzen", "History": "Verlauf",
        "Settings": "Einstellungen", "Changelog": "Änderungsprotokoll", "Pause": "Pause", "Resume": "Fortsetzen",
        "Cancel": "Abbrechen", "Delete": "Löschen",
        "Connections": "Verbindungen", "Download with MTD": "Mit MTD laden",
        "Global bandwidth limit": "Globales Datenvolumen-Limit",
        "Theme": "Design", "Light": "Hell", "Dark": "Dunkel",
        "Contrast": "Hoher Kontrast", "Language": "Sprache",
        "Grab site": "Site grabben", "List": "Liste",
        "Add all": "Alle hinzufügen", "Depth": "Tiefe", "Limit": "Limit",
        "Profile": "Profil", "Save folder profiles": "Ordner-Profile",
        "Grab media stream": "Medienstream aufnehmen",
        "Close": "Schließen", "Search": "Suchen",
        "Retry": "Erneut versuchen", "Clear": "Leeren",
    },
    "ar": {
        "Add URLs": "إضافة روابط", "Pause All": "إيقاف الكل",
        "Resume All": "استئناف الكل", "History": "السجل",
        "Settings": "الإعدادات", "Changelog": "سجل التغييرات", "Pause": "إيقاف", "Resume": "استئناف",
        "Cancel": "إلغاء", "Delete": "حذف", "Connections": "الاتصالات",
        "Download with MTD": "تنزيل عبر MTD",
        "Global bandwidth limit": "الحد الأقصى للنطاق الترددي العام",
        "Theme": "السمة", "Light": "فاتح", "Dark": "داكن",
        "Contrast": "تباين عالٍ", "Language": "اللغة",
        "Grab site": "اقتناص الموقع", "List": "قائمة",
        "Add all": "إضافة الكل", "Depth": "العمق", "Limit": "الحد",
        "Profile": "الملف الشخصي", "Save folder profiles": "ملفات المجلدات",
        "Grab media stream": "اقتناص بث الوسائط",
        "Close": "إغلاق", "Search": "بحث", "Retry": "إعادة المحاولة",
        "Clear": "مسح",
    },
    "bn": {
        "Add URLs": "ইউআরএল যোগ করুন", "Pause All": "সব পজ করুন",
        "Resume All": "সব চালু করুন", "History": "ইতিহাস",
        "Settings": "সেটিংস", "Changelog": "পরিবর্তন রেকর্ড", "Pause": "পজ", "Resume": "চালু",
        "Cancel": "বাতিল", "Delete": "মুছুন", "Connections": "কানেকশন",
        "Download with MTD": "MTD দিয়ে ডাউনলোড করুন",
        "Global bandwidth limit": "গ্লোবাল ব্যান্ডউইথ সীমা",
        "Theme": "থিম", "Light": "লাইট", "Dark": "ডার্ক",
        "Contrast": "উচ্চ কন্ট্রাস্ট", "Language": "ভাষা",
        "Grab site": "সাইট গ্র্যাব করুন", "List": "তালিকা",
        "Add all": "সব যোগ করুন", "Depth": "গভীরতা", "Limit": "সীমা",
        "Profile": "প্রোফাইল", "Save folder profiles": "ফোল্ডার প্রোফাইল",
        "Grab media stream": "মিডিয়া স্ট্রিম গ্র্যাব করুন",
        "Close": "বন্ধ করুন", "Search": "খুঁজুন", "Retry": "পুনরায় চেষ্টা",
        "Clear": "পরিষ্কার",
    },
}

_LANG_KEY = "language"
_STATE = {"lang": None}     # in-memory current language (live switch)


def _detect():
    """Best-supported language from the OS locale.

    Checks the usual environment variables in precedence order; a value
    like ``fr_FR.UTF-8`` maps to ``fr``. Unsupported locales fall back to
    English. ``LANGUAGE`` may hold a colon-separated preference list.
    """
    import os
    for var in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        raw = os.environ.get(var, "").strip()
        if not raw:
            continue
        entries = raw.split(":") if ":" in raw else [raw]
        for entry in entries:
            code = entry.split(".")[0].split("_")[0].lower()
            if code in _CATALOG:
                return code
    return "en"


def _init():
    if _STATE["lang"] is None:
        lang = settings.get(_LANG_KEY, "auto")
        _STATE["lang"] = lang if lang in _CATALOG else "auto"


def languages():
    """Available language codes, Auto first, then English."""
    return ["auto", "en"] + [c for c in _CATALOG if c not in ("auto", "en")]


def current():
    _init()
    lang = _STATE["lang"]
    if lang == "auto" or lang not in _CATALOG:
        return _detect()
    return lang


def set_language(code, persist=True):
    """Switch the live language (in-memory); optionally persist to settings.
    ``"auto"`` follows the OS locale; any other known code is used verbatim."""
    code = code if code in _CATALOG else "auto"
    _STATE["lang"] = code
    if persist:
        settings.set_many({_LANG_KEY: code})
    return code


def tr(s):
    """Translate a source (English) string into the current language.
    Unknown strings fall back to the source, so missing translations never
    crash the UI or leave blanks."""
    lang = current()
    if lang in ("en", "auto"):
        return s
    return _CATALOG.get(lang, {}).get(s, s)


def native_names():
    """Display names for the language picker (in their own language)."""
    names = {"auto": "Auto (" + _native_for(_detect()) + ")",
             "en": "English", "es": "Español", "fr": "Français",
             "de": "Deutsch", "ar": "العربية", "bn": "বাংলা"}
    return names


def _native_for(code):
    base = {"en": "English", "es": "Español", "fr": "Français",
            "de": "Deutsch", "ar": "العربية", "bn": "বাংলা"}
    return base.get(code, code)


def apply(root):
    """No-op hook for the future; kept so the app can call a single entry
    point. (Widget text is translated at creation via tr().)"""
    return root
