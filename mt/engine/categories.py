"""Automatic file categorization into OS-standard folders.

Documents / Music / Video / Pictures land in the OS-specific user folders;
anything else goes to the default download folder. Each category's folder
can be overridden (stored in settings).
"""

import os
import platform

DOCUMENTS = "documents"
MUSIC = "music"
VIDEO = "video"
PICTURES = "pictures"
OTHER = "other"

CATEGORIES = (DOCUMENTS, MUSIC, VIDEO, PICTURES, OTHER)

_LABELS = {DOCUMENTS: "Documents", MUSIC: "Music", VIDEO: "Video",
           PICTURES: "Pictures", OTHER: "Other"}

_AUDIO = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus",
          ".wma", ".aiff", ".mid", ".m4b"}
_VIDEO = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv",
          ".m4v", ".mpg", ".mpeg", ".ts", ".3gp"}
_IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg",
          ".tif", ".tiff", ".ico", ".heic", ".psd"}
_DOC = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
       ".txt", ".md", ".csv", ".rtf", ".odt", ".ods", ".epub", ".tex",
       ".json", ".xml", ".html", ".log"}
_ARCHIVE = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz",
            ".iso", ".apk", ".exe", ".dmg", ".msi"}


def category_of(filename):
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in _AUDIO:
        return MUSIC
    if ext in _VIDEO:
        return VIDEO
    if ext in _IMAGE:
        return PICTURES
    if ext in _DOC or ext in _ARCHIVE:
        return DOCUMENTS
    return OTHER


def label(cat):
    return _LABELS.get(cat, cat.title())


def _home():
    return os.path.expanduser("~")


def default_dirs():
    """OS-specific default folder for each category (OTHER = downloads)."""
    home = _home()
    system = platform.system()
    if system == "Windows":
        prof = os.environ.get("USERPROFILE") or home
        return {DOCUMENTS: os.path.join(prof, "Documents"),
                MUSIC: os.path.join(prof, "Music"),
                VIDEO: os.path.join(prof, "Videos"),
                PICTURES: os.path.join(prof, "Pictures"),
                OTHER: os.path.join(prof, "Downloads")}
    if system == "Darwin":
        return {DOCUMENTS: os.path.join(home, "Documents"),
                MUSIC: os.path.join(home, "Music"),
                VIDEO: os.path.join(home, "Movies"),
                PICTURES: os.path.join(home, "Pictures"),
                OTHER: os.path.join(home, "Downloads")}
    # Linux/other
    return {DOCUMENTS: os.path.join(home, "Documents"),
            MUSIC: os.path.join(home, "Music"),
            VIDEO: os.path.join(home, "Videos"),
            PICTURES: os.path.join(home, "Pictures"),
            OTHER: os.path.join(home, "Downloads")}


def dir_for(category, overrides=None, base=None):
    """Destination dir for a category.

    With ``base`` (a save-folder profile): files go to
    ``base/<Label>`` (``Other`` → ``base`` itself) instead of the
    OS-default/override folders. Otherwise a user override wins, then the
    OS default.
    """
    overrides = overrides or {}
    if base:
        return base if category == OTHER else os.path.join(base, _LABELS[category])
    return overrides.get(category) or default_dirs()[category]


def destination_for(filename, overrides=None, base=None):
    """Where a file of this name should be saved (category-aware, no
    explicit user folder)."""
    return dir_for(category_of(filename), overrides, base=base)
