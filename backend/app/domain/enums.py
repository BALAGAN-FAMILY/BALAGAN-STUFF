import enum


class SubscriptionStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    PAUSED = "paused"
    CANCELLED = "cancelled"


class PaymentStatus(str, enum.Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    REFUNDED = "refunded"


class PaymentProvider(str, enum.Enum):
    ROBOKASSA = "robokassa"
    ADMIN_GRANT = "admin_grant"


class JobOperation(str, enum.Enum):
    CREATE = "create"
    UPDATE_EXPIRY = "update_expiry"
    ENABLE = "enable"
    DISABLE = "disable"
    DELETE = "delete"
    SYNC = "sync"


class JobStatus(str, enum.Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
