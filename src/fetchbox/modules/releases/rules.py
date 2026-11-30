"""Download rules (Settings > Download rules), as release decisions use them.

Words match a release's name as whole words, whatever separates them there: "x265"
matches Movie.2021.1080p.x265-GRP but not x2650; "web dl" matches WEB-DL and WEB.DL.

- Never, on Everything: never taken, for every media type, no exceptions
- Never, on a type: never taken for that type
- Must include: when any are set, a release's name must contain at least one
- Prefer: each one in a release's name ranks it higher (+10); advanced patterns are
  regular expressions with their own score (negative to rank lower)

For video, Prefer words and patterns become formats in the release's score (shown with
it: "Prefer: REPACK +10"); for music, they rank releases among equally good ones.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fetchbox.modules.profiles.formats import FormatSpec, PatternCondition
from fetchbox.modules.system.config import RulesConfig

PREFER_SCORE = 10
KIND_NAMES = {"movie": "Movies", "series": "TV", "music": "Music"}


def word_pattern(word: str) -> str:
    """A whole-word, separator-agnostic pattern for a word or phrase."""
    parts = [re.escape(p) for p in re.split(r"[\s._\-]+", word.strip()) if p]
    return r"(?<![A-Za-z0-9])" + r"[\s._\-]+".join(parts) + r"(?![A-Za-z0-9])"


@dataclass
class Compiled:
    never: list[tuple[str, re.Pattern[str], str]] = field(default_factory=list)  # word, rx, where
    must: list[tuple[str, re.Pattern[str]]] = field(default_factory=list)
    prefer: list[tuple[str, re.Pattern[str], int]] = field(default_factory=list)  # name, rx, score

    def never_hit(self, title: str) -> str | None:
        for word, rx, where in self.never:
            if rx.search(title):
                return f"its name contains {word!r} (Never, on {where})"
        return None

    def must_miss(self, title: str) -> str | None:
        if self.must and not any(rx.search(title) for _w, rx in self.must):
            words = ", ".join(repr(w) for w, _rx in self.must)
            return f"its name contains none of {words} (Must include)"
        return None

    def bonus(self, title: str) -> int:
        return sum(score for _n, rx, score in self.prefer if rx.search(title))

    def rules(self) -> list[Callable[..., str | None]]:
        """As decision rules: (candidate, parsed, target) -> why it's rejected, or None."""
        out: list[Callable[..., str | None]] = []
        if self.never:
            out.append(lambda c, _p, _t: self.never_hit(c.title))
        if self.must:
            out.append(lambda c, _p, _t: self.must_miss(c.title))
        return out

    def formats(self) -> tuple[list[FormatSpec], dict[str, int]]:
        """Prefer words and patterns as formats, with their scores (video)."""
        specs, scores = [], {}
        for i, (name, rx, score) in enumerate(self.prefer):
            fid = f"rules:{i}"
            cond = PatternCondition(type="release_title", pattern=rx.pattern)
            specs.append(FormatSpec(id=fid, name=name, conditions=(cond,)))
            scores[fid] = score
        return specs, scores


def compile_rules(cfg: RulesConfig, kind: str) -> Compiled:
    k = cfg.of(kind)
    where = KIND_NAMES.get(kind, kind)
    out = Compiled()
    for w in cfg.never:
        out.never.append((w, re.compile(word_pattern(w), re.I), "Everything"))
    for w in k.never:
        out.never.append((w, re.compile(word_pattern(w), re.I), where))
    out.must = [(w, re.compile(word_pattern(w), re.I)) for w in k.must]
    out.prefer = [(f"Prefer: {w}", re.compile(word_pattern(w), re.I), PREFER_SCORE)
                  for w in k.prefer]  # fmt: skip
    for p in k.patterns:
        label = p.name or p.pattern
        out.prefer.append((f"Pattern: {label}", re.compile(p.pattern, re.I), p.score))
    return out


def preview(cfg: RulesConfig, kind: str, titles: list[str]) -> list[dict[str, Any]]:
    """What the rules make of some release names: taken or not, and the score they add."""
    c = compile_rules(cfg, kind)
    return [
        {"title": t, "rejected": c.never_hit(t) or c.must_miss(t), "bonus": c.bonus(t),
         "matched": [n for n, rx, _s in c.prefer if rx.search(t)]}
        for t in titles
    ]  # fmt: skip


async def default_profile_id(profiles: Any, cfg: RulesConfig, kind: str) -> str | None:
    """The quality profile a new title of this type gets: the one chosen in Download rules,
    else 1080p (Lossless for music), else the best one for its media (video or music).
    The pages pick the same (web/src/lib/kinds.ts, defaultProfileId)."""
    from fetchbox.modules.profiles.service import FALLBACK_PROFILE

    media = "music" if kind == "music" else "video"
    every = await profiles.list_profiles()
    # each type has its own profiles (a plugin's type: none; any one does)
    mine = [p for p in every if p.kind == kind] or [p for p in every if p.media == media]
    chosen = cfg.of(kind).default_profile_id
    if chosen and any(p.id == chosen for p in mine):
        return chosen
    if chosen and kind in ("movie", "series"):  # one from before each type had its own
        try:
            return str((await profiles.for_kind(chosen, kind)).id)
        except Exception:  # gone, or the wrong media: the fallback below
            pass
    named = next((p for p in mine if p.name == FALLBACK_PROFILE[media]), None)
    return named.id if named else (mine[0].id if mine else None)
