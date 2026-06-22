from packages.common.config import get_settings
from packages.db.base import Base
from packages.db.session import create_engine_from_url


def main() -> None:
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


if __name__ == "__main__":
    main()
