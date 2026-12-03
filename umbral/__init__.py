__version__ = "v.103"


def format_version(version: str = __version__) -> str:
    text = str(version or "").strip()
    if not text:
        return ""
    return text if text.lower().startswith("v") else f"v{text}"
__app_name__ = "Umbral"
