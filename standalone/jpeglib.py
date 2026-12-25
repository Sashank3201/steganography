"""Takes the place of the library with this name, which does not exist for browsers.

It opens JPEG files without decoding them completely. The engine only needs it for changing JPEG
files directly, and in_browser.py makes sure that it is never asked to do that.
"""

from types import SimpleNamespace

version = SimpleNamespace(set=lambda _: None)


def read_dct(_: str) -> None:
    raise NotImplementedError("JPEG files cannot be changed in the browser.")
