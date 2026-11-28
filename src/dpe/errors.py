class DPEError(Exception):
    code = 2


class IntegrityFailure(DPEError):
    code = 3
