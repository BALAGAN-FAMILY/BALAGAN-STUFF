class XrayError(Exception):
    pass


class XrayAuthError(XrayError):
    pass


class XrayClientNotFoundError(XrayError):
    pass


class XrayNetworkError(XrayError):
    pass
