import datetime as dt

from appcore.shell.settings import Block, FeatureSettings, LinkSettings, ShellSettings


class DemoFeatures(FeatureSettings):
    compost: bool = True


class DemoLinks(LinkSettings):
    nursery: str | None = None


class Watering(Block):
    """The demo's own settings, one of each kind the shared options don't use."""

    hour: int = 18
    minute: int = 0
    since: dt.date | None = None


class DemoSettings(ShellSettings):
    app_name: str = "demo"
    features: DemoFeatures = DemoFeatures()
    links: DemoLinks = DemoLinks()
    watering: Watering = Watering()
