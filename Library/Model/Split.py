"""The walk-forward splitter: calendar-month training and validation folds and a held-out test window, with optional purge and embargo gaps.

`SplitAPI.walk_forward_folds` is the single entry point.
"""
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
from typing import Union

class SplitAPI:
    """Splits a date range into walk-forward folds and a test window.

    A fold is a pair `((train_start, train_stop), (validation_start, validation_stop))`, with `None` for the validation when the fold only trains.
    """

    @staticmethod
    def _purged_(train: tuple, purge: Union[int, None]) -> tuple:
        """Trims the end of a training window so it stops `purge` days before its validation starts.

        Args:
            train: The training window `(start, stop)`.
            purge: The days to cut; none when missing or zero.

        Returns:
            The trimmed window, or the original when trimming would leave it empty.
        """
        if not purge: return train
        start, stop = train
        trimmed = stop - timedelta(days=purge)
        return (start, trimmed) if trimmed > start else train

    @staticmethod
    def _embargoed_(train: tuple, previous: Union[tuple, None], embargo: Union[int, None]) -> tuple:
        """Delays the start of a training window until `embargo` days after the previous fold's end.

        Args:
            train: The training window `(start, stop)`.
            previous: The previous fold's last window, or None for the first fold.
            embargo: The days to wait; none when missing or zero.

        Returns:
            The shortened window, or the original when the delay would fall outside it.
        """
        if not embargo or previous is None: return train
        start, stop = train
        resumed = previous[1] + timedelta(days=embargo)
        return (resumed, stop) if start < resumed < stop else train

    @classmethod
    def _guarded_(cls, folds: list, purge: Union[int, None], embargo: Union[int, None], rolling: bool) -> list:
        """Applies the purge and the embargo to every fold.

        The embargo only applies to rolling windows, whose start moves forward; an anchored window always starts at the beginning. The purge only applies to folds that have a validation window.

        Args:
            folds: The folds as built.
            purge: The days cut from the end of each training window.
            embargo: The days between the previous fold and a rolling training window.
            rolling: True when the training window rolls instead of growing from the start.

        Returns:
            The guarded folds.
        """
        if not purge and not embargo: return folds
        guarded, previous = [], None
        for train, validation in folds:
            window = cls._embargoed_(train, previous, embargo) if rolling else train
            window = cls._purged_(window, purge) if validation is not None else window
            guarded.append((window, validation))
            previous = validation or train
        return guarded

    @classmethod
    def walk_forward_folds(cls, start: datetime, stop: datetime, training: int, validation: int, testing: int,
                           rolling: bool, purge: Union[int, None] = None, embargo: Union[int, None] = None) -> tuple[list, Union[tuple, None]]:
        """Builds the walk-forward folds and the test window of a date range.

        The last `testing` months are held out as the test window; the rest is walked with a training window of `training` months followed by a validation window of `validation` months, advancing one validation window at a time. Without validation there is one training-only fold; without training the validation takes the last `validation` months of the range as one fold; when no full fold fits, one training-only fold covers the range.

        Args:
            start: The start of the range.
            stop: The end of the range.
            training: The training length in months; zero or less for a single fold.
            validation: The validation length in months; zero or less for no validation.
            testing: The test length in months; zero or less for no test.
            rolling: True for a sliding training window, False for one anchored at `start`.
            purge: The days removed before each validation window.
            embargo: The days left between the previous fold and a rolling training window.

        Returns:
            The folds and the test window `(start, stop)`, None when there is no test.
        """
        test = None
        inner_stop = stop
        if testing > 0:
            test_start = max(start, (stop - relativedelta(months=testing)).replace(hour=0, minute=0, second=0, microsecond=0))
            test = (test_start, stop)
            inner_stop = test_start
        folds = []
        if validation <= 0:
            folds.append(((start, inner_stop), None))
        elif training <= 0:
            split = max(start, inner_stop - relativedelta(months=validation))
            folds.append(((start, split), (split, inner_stop)))
        else:
            cursor = start
            while True:
                train_start = cursor if rolling else start
                train_stop = cursor + relativedelta(months=training)
                validation_stop = train_stop + relativedelta(months=validation)
                if validation_stop > inner_stop or train_stop >= inner_stop: break
                folds.append(((train_start, train_stop), (train_stop, validation_stop)))
                cursor = cursor + relativedelta(months=validation)
            if not folds: folds.append(((start, inner_stop), None))
        return cls._guarded_(folds, purge, embargo, rolling), test

__all__ = ["SplitAPI"]