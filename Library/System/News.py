"""When the releases of the economic calendar hold a product back.

Main class: `NewsAPI`, the windows around the releases, which the hard limit `News` asks.
"""
import math

from bisect import bisect_right
from datetime import date, datetime, timedelta
from typing import Any, Union

from Library.Database.Dataframe import pl
from Library.Indicator.Fundamental.Calendar import CalendarAPI

class NewsAPI:
    """The windows in which nothing new may be opened, from some minutes before a release to some minutes after it.

    A release counts for the products that have its currency on either side, and one of `All` for every product. The calendar is given by `load`,
    again and again in a live run. `Reach` is how long a window is and `Closes` whether its start closes what is held. In a week it has no release of at all nothing can be known, so that week holds everything back.
    """

    def __init__(self, setting: list) -> None:
        """Starts without a calendar.

        Args:
            setting: What `read` returned.
        """
        impact, before, after, *action = setting
        self._impacts_: tuple = self._levels_()[self._levels_().index(impact):]
        self._before_, self._after_ = timedelta(minutes=before), timedelta(minutes=after)
        self.Reach: timedelta = self._before_ + self._after_
        self.Closes: bool = action == ["Close"]
        self._windows_: dict[str, tuple[list, list, list]] = {}
        self._weeks_: set[date] = set()
        self._starts_: list[datetime] = []
        self._told_, self._next_ = datetime.min, datetime.max

    @staticmethod
    def _levels_() -> tuple:
        """Lists the impacts a release may have, the smallest first; a holiday has none."""
        return "Low", "Medium", "High"

    @classmethod
    def read(cls, value: Any) -> list:
        """Reads the setting.

        Args:
            value: The smallest impact that counts, the minutes before and after a release, and what the start of a window does beside cancelling what waits: `Stop` (nothing) or `Close` (what is held closes too).

        Returns:
            The impact and the minutes, followed by `Close` when it closes.

        Raises:
            ValueError: If it is anything else, or a window without a length.
        """
        impact, *minutes = value if isinstance(value, (list, tuple)) else (value,)
        minutes, action = minutes[:2], minutes[2:]
        given, name = " ".join(map(str, value if isinstance(value, (list, tuple)) else (value,))), str(impact).capitalize()
        if len(minutes) < 2 or name not in cls._levels_() or action not in ([], ["Stop"], ["Close"]): raise ValueError(f"Limit News: Refused · {given} is not an impact ({' · '.join(cls._levels_())}), the minutes before and after, and Stop or Close")
        try: before, after = (math.nan if isinstance(each, bool) else float(each) for each in minutes)
        except (TypeError, ValueError): before = after = math.nan
        if not (0.0 <= before < math.inf and 0.0 <= after < math.inf and before + after > 0.0): raise ValueError(f"Limit News: Refused · {given} holds no two numbers of minutes, zero or more, that make a window")
        return [name, before, after, *(["Close"] if action == ["Close"] else [])]

    def load(self, releases: pl.DataFrame) -> None:
        """Takes the calendar as it is known now, in place of what it was.

        Args:
            releases: The releases (`CalendarAPI.releases`) of every impact, since any of them shows that its week is known.
        """
        self._weeks_ = {CalendarAPI.sunday(moment) for moment in releases["Timestamp"].to_list()}
        self._windows_ = {}
        for moment, currency, impact, title in releases.select("Timestamp", "Currency", "Impact", "Title").iter_rows():
            if impact not in self._impacts_: continue
            starts, stops, reasons = self._windows_.setdefault(currency, ([], [], []))
            starts.append(moment - self._before_)
            stops.append(moment + self._after_)
            reasons.append(f"News {currency} {title} at {moment:%H:%M}")
        self._starts_ = sorted({start for starts, _, _ in self._windows_.values() for start in starts})
        self._advance_(self._told_)

    def _advance_(self, moment: datetime) -> None:
        """Finds the next start that is still to be told.

        Args:
            moment: The moment up to which they were.
        """
        place = bisect_right(self._starts_, moment)
        self._told_, self._next_ = moment, self._starts_[place] if place < len(self._starts_) else datetime.max

    def _concerning_(self, assets: tuple) -> list[tuple]:
        """Returns the windows that concern a product.

        Args:
            assets: Its two assets.
        """
        return [self._windows_[currency] for currency in dict.fromkeys((*map(CalendarAPI.currency, assets), "All")) if currency in self._windows_]

    def window(self, assets: tuple, now: datetime) -> Union[str, None]:
        """Tells which release holds a product back at a moment.

        Args:
            assets: The product's two assets.
            now: The moment, naive and in UTC.

        Returns:
            The release, the earliest whose window still runs, or `None` outside every window.
        """
        for starts, stops, reasons in self._concerning_(assets):
            place = bisect_right(stops, now)
            if place < len(stops) and starts[place] <= now: return reasons[place]
        return None

    def near(self, assets: tuple, now: datetime) -> Union[str, None]:
        """Tells why a product may open nothing at a moment.

        Args:
            assets: The product's two assets.
            now: The moment, naive and in UTC.

        Returns:
            The release that holds it back, or that the calendar does not hold the week; `None` when it may.
        """
        week = CalendarAPI.sunday(now)
        return self.window(assets, now) if week in self._weeks_ else f"News Unknown · No calendar for the week of {week.isoformat()}"

    def next(self, assets: tuple, now: datetime) -> Union[datetime, None]:
        """Returns when the next window of a product starts, after a moment.

        Args:
            assets: The product's two assets.
            now: The moment, naive and in UTC.
        """
        return min((starts[place] for starts, _, _ in self._concerning_(assets) if (place := bisect_right(starts, now)) < len(starts)), default=None)

    def due(self, now: datetime) -> bool:
        """Tells whether a window of any product started since this last said so.

        Args:
            now: The moment, naive and in UTC.
        """
        if now < self._next_: return False
        self._advance_(now)
        return True

    def missing(self, start: datetime, stop: datetime) -> list[str]:
        """Lists the weeks of a span the calendar does not hold.

        Args:
            start: The first moment.
            stop: The last one.

        Returns:
            The day that starts each, as ISO text.
        """
        week, last = CalendarAPI.sunday(start), CalendarAPI.sunday(stop)
        return [each.isoformat() for each in (week + timedelta(days=7 * place) for place in range((last - week).days // 7 + 1)) if each not in self._weeks_]

__all__ = ["NewsAPI"]