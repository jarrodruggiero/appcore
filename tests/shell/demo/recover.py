"""A way back in for somebody who has lost every way in: `python -m demo.recover`."""

from appcore.shell.recover import main

from . import models  # noqa: F401  (declares the tables)
from .settings import DemoSettings

if __name__ == "__main__":
    raise SystemExit(main(DemoSettings))
