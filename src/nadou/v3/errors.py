"""One error shape for every v3 endpoint: ``{"code": "...", "message": "...", ...extra}``."""


class V3Error(Exception):
    def __init__(self, status: int, code: str, message: str, **extra) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def body(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


def not_found(what: str = "记录") -> V3Error:
    return V3Error(404, "not_found", f"{what}不存在")
