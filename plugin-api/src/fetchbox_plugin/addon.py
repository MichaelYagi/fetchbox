"""Add-ons: something added to titles Fetchbox already has (subtitles, artwork).

    class Subtitles(Addon):
        id = "subtitles"
        name = "Subtitles"
        applies_to = {"movie", "series"}
        settings = SubtitleSettings

        @on("file.imported")
        async def fetch(self, ctx, event): ...

        @action("Search subtitles", on="item")
        async def search_now(self, ctx, item): ...

        @every(hours=24)
        async def retry_missing(self, ctx): ...

Handlers run as background jobs after the event's own work is done, so a slow or failing
add-on never delays an import.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, ClassVar, Literal, TypeVar

from fetchbox_plugin.events import PUBLIC_EVENTS
from fetchbox_plugin.settings import Settings

F = TypeVar("F", bound=Callable[..., Any])
# a movie or show; a season or album; an episode...; the whole library (on the plugin's card)
Level = Literal["title", "group", "item", "library"]
LEVELS: tuple[Level, ...] = ("title", "group", "item", "library")
MIN_EVERY = timedelta(minutes=5)


@dataclass(frozen=True)
class OnSpec:
    events: tuple[str, ...]


@dataclass(frozen=True)
class ActionSpec:
    label: str
    level: Level
    needs_file: bool = False


@dataclass(frozen=True)
class EverySpec:
    interval: timedelta


@dataclass(frozen=True)
class PanelSpec:
    level: Level
    title: str


def on(*events: str) -> Callable[[F], F]:
    """Run the method for each of these public events: ``async def m(self, ctx, event)``."""
    if not events:
        raise ValueError("@on needs at least one event")
    unknown = [e for e in events if e not in PUBLIC_EVENTS]
    if unknown:
        raise ValueError(f"not public events: {', '.join(unknown)} (see PUBLIC_EVENTS)")

    def deco(fn: F) -> F:
        fn.__fetchbox_on__ = OnSpec(tuple(events))  # type: ignore[attr-defined]
        return fn

    return deco


def action(label: str, *, on: Level = "item", needs_file: bool = False) -> Callable[[F], F]:
    """A button on each title, group or item: ``async def m(self, ctx, item)``. `item` is the
    title's id, the item's id, or for a group "<title id>:<group>" (a show's season: its
    number, "…:2"; shown on season rows from Fetchbox 0.10.4). Or, with
    ``on="library"``, one button for the whole library on the plugin's card in Settings >
    Plugins: ``async def m(self, ctx)`` (Fetchbox 0.10.4 or later). Runs as a job and shows
    its progress and result. ``needs_file=True``: disabled where there's no downloaded file
    yet (an item without one; a season or title without any), saying so (Fetchbox 0.10.4)."""
    if on not in LEVELS:
        raise ValueError(f"on= is one of {', '.join(LEVELS)}")
    if not label.strip():
        raise ValueError("an action needs a label")

    def deco(fn: F) -> F:
        fn.__fetchbox_action__ = ActionSpec(label, on, needs_file)  # type: ignore[attr-defined]
        return fn

    return deco


@dataclass(frozen=True)
class ChooserSpec:
    label: str
    level: Level
    needs_file: bool
    apply: str  # the method given the chosen ids


def chooser(
    label: str, *, apply: str, on: Level = "item", needs_file: bool = False
) -> Callable[[F], F]:
    """A button that opens a list to choose from (API 1.2, Fetchbox 0.10.31): ``async def
    m(self, ctx, item) -> Choices``. Fetchbox shows the list in a dialog, with filters and
    a checkbox per row; the ones ticked go to the ``apply`` method, ``async def a(self,
    ctx, item, ids: list[str])``, run as a job (its message shown, as an action's)."""
    if on not in LEVELS or on == "library":
        raise ValueError("on= is title, group or item")
    if not label.strip() or not apply.strip():
        raise ValueError("a chooser needs a label and an apply method")

    def deco(fn: F) -> F:
        fn.__fetchbox_chooser__ = ChooserSpec(label, on, needs_file, apply)  # type: ignore[attr-defined]
        return fn

    return deco


def every(*, days: float = 0, hours: float = 0, minutes: float = 0) -> Callable[[F], F]:
    """A scheduled job, shown in Fetchbox's job list: ``async def m(self, ctx)``."""
    interval = timedelta(days=days, hours=hours, minutes=minutes)
    if interval < MIN_EVERY:
        raise ValueError(
            f"@every runs at most every {int(MIN_EVERY.total_seconds() // 60)} minutes"
        )

    def deco(fn: F) -> F:
        fn.__fetchbox_every__ = EverySpec(interval)  # type: ignore[attr-defined]
        return fn

    return deco


def panel(*, on: Level, title: str) -> Callable[[F], F]:
    """A panel on the title page: ``async def m(self, ctx, item) -> Panel``. Fetchbox draws
    it in its own style, so plugins ship no JavaScript."""
    if on not in LEVELS:
        raise ValueError(f"on= is one of {', '.join(LEVELS)}")

    def deco(fn: F) -> F:
        fn.__fetchbox_panel__ = PanelSpec(on, title)  # type: ignore[attr-defined]
        return fn

    return deco


@dataclass
class Panel:
    """What a panel shows: a status line, a table, and buttons for the add-on's actions."""

    status: str = ""
    table: list[dict[str, Any]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)  # labels of @action methods
    # nothing left to do for this title (its subtitles all there): the add-on's buttons for
    # the title aren't offered. (Added in 1.1: check ``"done" in Panel.__dataclass_fields__``
    # to run on Fetchbox with API 1.0 too.)
    done: bool = False


@dataclass
class Choice:
    """One row of a chooser's list."""

    id: str  # given back to the apply method when ticked
    cells: dict[str, Any]  # column -> what it shows
    tags: list[str] = field(default_factory=list)  # filters it matches ("By people")
    group: str = ""  # its group, a filter of its own ("English")
    mark: str = ""  # shown beside it ("Downloaded")


@dataclass
class Choices:
    """What a chooser offers: the columns, the rows, the filters to offer."""

    columns: list[str]
    items: list[Choice] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)  # tags offered as filters
    intro: str = ""  # a line above the list
    note: str = ""  # a count or summary ("2 downloaded")
    confirm: str = "Download"  # the button's label
    empty: str = "Nothing found"  # said when there are no rows


class Addon:
    """Something that reacts to Fetchbox: methods decorated with ``@on`` (events),
    ``@action`` (buttons), ``@every`` (schedules) and ``@panel`` (title page panels). List it
    in your Plugin's ``contributes``; ``settings = MySettings`` gives it settings."""

    id: ClassVar[str]
    name: ClassVar[str]
    applies_to: ClassVar[frozenset[str] | set[str] | None] = None  # media kinds; None: all
    settings_model: ClassVar[type[Settings] | None] = None

    settings: Any = None  # the validated settings, set by Fetchbox before any method runs

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        model = cls.__dict__.get("settings")
        if isinstance(model, type) and issubclass(model, Settings):
            cls.settings_model = model  # `settings = MySettings` declares the model

    @classmethod
    def handlers(cls) -> dict[str, list[tuple[str, Any]]]:
        """The add-on's decorated methods by what they are: on, action, every, panel."""
        out: dict[str, list[tuple[str, Any]]] = {
            "on": [], "action": [], "every": [], "panel": [], "chooser": []
        }  # fmt: skip
        for name in dir(cls):
            fn = getattr(cls, name, None)
            for what in out:
                if (spec := getattr(fn, f"__fetchbox_{what}__", None)) is not None:
                    out[what].append((name, spec))
        return out
