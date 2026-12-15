"""One extreme or reference of a bar: the ask, mid and bid ticks at which it occurred.

`PointAPI` is a plain dataclass; its `Ask`, `Mid` and `Bid` properties read the price of the matching tick.
"""
from typing import Union, ClassVar
from dataclasses import dataclass

from Library.Database.Dataclass import DataclassAPI
from Library.Market.Price import PriceAPI
from Library.Market.Tick import TickAPI

@dataclass
class PointAPI(DataclassAPI):
    """A bar's point (gap, open, high, low or close) as three ticks, one per price side.

    The three ticks may be the same object (gap, open and close share one tick for all sides).
    """

    _flatten_: ClassVar[tuple[str, ...]] = ("AskTick", "MidTick", "BidTick")

    AskTick: Union[TickAPI, None] = None
    MidTick: Union[TickAPI, None] = None
    BidTick: Union[TickAPI, None] = None

    @property
    def Ask(self) -> Union[PriceAPI, None]:
        """The ask price of the ask tick.

        Returns:
            The price, or `None` without an ask tick.
        """
        return self.AskTick.Ask if self.AskTick is not None else None

    @property
    def Mid(self) -> Union[PriceAPI, None]:
        """The mid price of the mid tick.

        Returns:
            The price, or `None` without a mid tick.
        """
        return self.MidTick.Mid if self.MidTick is not None else None

    @property
    def Bid(self) -> Union[PriceAPI, None]:
        """The bid price of the bid tick.

        Returns:
            The price, or `None` without a bid tick.
        """
        return self.BidTick.Bid if self.BidTick is not None else None