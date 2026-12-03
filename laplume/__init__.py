"""La Plume Lumineuse 3 — liseuse qui lit les livres à voix haute."""

APP_NAME = "La Plume Lumineuse"
APP_VERSION = "3.3.0"
# Format "utilisateur/depot" sur GitHub pour les mises à jour internes.
GITHUB_REPO = "angelus57600-del/LaPlumeLumineuse3"


def short_version() -> str:
    """'3.1.0' -> '3.1' (for window title, splash screen and downloads)."""
    parts = APP_VERSION.split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else APP_VERSION
