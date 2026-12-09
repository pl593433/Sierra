"""Restrict file exports to a dedicated directory with no overwrites."""
from core.local_data import DOWNLOADS_DIR
from .auth import GoogleIntegrationError

DOWNLOADS = DOWNLOADS_DIR / "SIERRA Google"


def save_download(filename, data):
    if filename in {".", ".."} or any(ch in filename for ch in ("/", "\\", "\x00")):
        raise GoogleIntegrationError("Provide a filename without a path.")
    DOWNLOADS.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = DOWNLOADS / filename
    try:
        with target.open("xb") as file:
            file.write(data)
    except FileExistsError:
        raise GoogleIntegrationError("A download with this filename already exists.") from None
    return {"saved_to": str(target), "bytes": len(data)}
