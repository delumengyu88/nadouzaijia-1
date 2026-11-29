"""Local disk (or in-memory in tests) for 片单 source files. Never writes COS."""

from nadou.config import get_settings
from nadou.v3.storage import LocalStorage, MemoryStorage

_override = None


def set_recognize_storage(store) -> None:
    global _override
    _override = store


def recognize_storage():
    if _override is not None:
        return _override
    settings = get_settings()
    root = settings.recognize_dir.strip() or (
        settings.v3_local_storage_dir.rstrip("/") + "/recognize"
    )
    return LocalStorage(root)


def delete_key(key: str) -> None:
    store = recognize_storage()
    if hasattr(store, "delete"):
        store.delete(key)
        return
    # MemoryStorage / LocalStorage gain delete() below; keep a fallback for older fakes.
    if isinstance(store, MemoryStorage):
        store.objects.pop(key, None)
