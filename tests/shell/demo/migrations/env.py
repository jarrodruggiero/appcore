from demo.models import Base
from demo.settings import DemoSettings

from appcore.shell.migrating import run

run(Base.metadata, DemoSettings)
