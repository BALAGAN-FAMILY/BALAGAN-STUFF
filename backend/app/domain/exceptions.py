class BalaganError(Exception):
    pass


class UserBannedError(BalaganError):
    pass


class UserNotFoundError(BalaganError):
    pass


class PlanNotFoundError(BalaganError):
    pass


class ActiveSubscriptionExistsError(BalaganError):
    pass


class NoActiveSubscriptionError(BalaganError):
    pass


class PaymentNotFoundError(BalaganError):
    pass


class DuplicatePaymentEventError(BalaganError):
    pass


class InvalidWebhookSignatureError(BalaganError):
    pass


class VpnNodeNotFoundError(BalaganError):
    pass


class VpnClientNotFoundError(BalaganError):
    pass


class JobNotFoundError(BalaganError):
    pass
