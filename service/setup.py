"""Prepare the database and the file storage. Run this before every start of a new version:

python -m service.setup
"""

from service.backend import Backend
from service.db.connection import migrate
from service.settings import Settings


def main() -> None:
    backend = Backend.connect(Settings())
    migrate(backend.engine)
    backend.storage.prepare()
    backend.close()
    print("The database and the file storage are ready.")


if __name__ == "__main__":
    main()
