"""Entry point: checks the course, then prints the pocket card of every card into `Academy.pdf`.

Run it after a change: `python Academy/Kit/Build.py`. `BuildAPI` checks the list of cards (unique names, known links,
nothing that needs a later card, a page for every ready card) and the formulas behind the pictures, each against a
separate calculation.
"""
import sys
import json
import subprocess
from re import search, DOTALL
from pathlib import Path
from random import Random
from shutil import which
from tempfile import TemporaryDirectory

import numpy as np
from pypdf import PdfReader, PdfWriter
from scipy.optimize import linear_sum_assignment

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Library.Utility.Path import traceback_root

class BuildAPI:

    """Checks the course and prints its pocket cards."""

    def __init__(self) -> None:
        """Reads the list of cards."""
        self._folder_ = traceback_root() / "Academy"
        self._list_ = (self._folder_ / "Kit" / "List.js").read_text(encoding="utf-8")
        self._levels_ = self._read_("LEVELS")
        self._stages_ = self._read_("STAGES")
        self._topics_ = self._read_("TOPICS")
        self._cards_ = self._read_("CARDS")

    def _read_(self, name: str) -> list:
        """Reads one array of the list, written as plain JSON inside the script.

        Args:
            name: The constant holding the array.

        Returns:
            The array.
        """
        return json.loads(search(rf"const {name} = (\[.*?\]);", self._list_, DOTALL).group(1))

    def _page_(self, card: dict) -> Path:
        """Locates the page of a card.

        Args:
            card: One entry of the list.

        Returns:
            The path of its page.
        """
        return self._folder_ / "Cards" / f"{card['id']}.html"

    @staticmethod
    def _find_browser_() -> str:
        """Finds an installed browser that can print a page.

        Returns:
            The path of the browser.

        Raises:
            FileNotFoundError: Neither Chrome, Chromium nor Edge is installed.
        """
        names = ("chrome", "google-chrome", "chromium", "msedge", "microsoft-edge")
        places = (
            "C:/Program Files/Google/Chrome/Application/chrome.exe",
            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        found = [path for path in map(which, names) if path] + [path for path in places if Path(path).exists()]
        if not found: raise FileNotFoundError("Print needs Chrome, Chromium or Edge")
        return found[0]

    def check_list(self) -> list[str]:
        """Checks the stages, the links, the order and the pages of the cards.

        Returns:
            The problems found, empty when the list is sound.
        """
        problems, known = [], set()
        stages = {stage["name"] for stage in self._stages_}
        for card in self._cards_:
            name = card["id"]
            if name in known: problems.append(f"{name} is listed twice")
            if card["stage"] not in stages: problems.append(f"{name} is in an unknown stage: {card['stage']}")
            if not 0 <= card["level"] < len(self._levels_): problems.append(f"{name} has an unknown level: {card['level']}")
            problems.extend(f"{name} needs {need}, which is unknown or comes later" for need in card["needs"] if need not in known)
            if card["ready"] != self._page_(card).exists(): problems.append(f"{name} has ready = {card['ready']}, but its page says otherwise")
            known.add(name)
        problems.extend(f"Topic {topic['name']} names an unknown card: {name}" for topic in self._topics_ for name in topic["cards"] if name not in known)
        problems.extend(f"{page.name} is in no list" for page in (self._folder_ / "Cards").glob("*.html") if page.stem not in known)
        return problems

    def check_loans(self) -> list[str]:
        """Checks `Formulas.matchLoans` against the best possible pairing of savers and projects in random villages.

        The formula counts who says yes; this pairs people one by one and keeps the pairing that earns the most.

        Returns:
            The problems found, empty when both agree everywhere.
        """
        random, villages = Random(7), []
        for _ in range(300):
            savers = [random.randint(0, 15) for _ in range(random.randint(1, 9))]
            projects = [random.randint(0, 15) for _ in range(random.randint(1, 9))]
            villages.append((savers, projects, random.randint(0, 30) / 2))
        script = (self._folder_ / "Kit" / "Formulas.js").read_text(encoding="utf-8")
        script += f"\nconsole.log(JSON.stringify({json.dumps(villages)}.map(([savers, projects, rate]) => Formulas.matchLoans(savers, projects, rate, 100))))"
        answers = json.loads(subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=True, timeout=60).stdout)
        problems = []
        for (savers, projects, rate), answer in zip(villages, answers):
            # A pair that cannot agree earns nothing; the small bonus makes a loan that earns 0% count as a loan
            earned = np.array([[project + 1e-6 if saver <= rate <= project else 0 for project in projects] for saver in savers])
            rows, columns = linear_sum_assignment(earned, maximize=True)
            chosen = earned[rows, columns]
            loans, total = int((chosen > 0).sum()), float(chosen.sum())
            expected = (loans, total, loans * rate, total - loans * rate)
            if not np.allclose(expected, (answer["loans"], answer["total"], answer["interest"], answer["profit"]), atol=1e-4):
                problems.append(f"matchLoans differs at {rate}% for savers {savers} and projects {projects}")
        return problems

    @staticmethod
    def _print_page_(browser: str, page: Path, target: Path) -> None:
        """Prints one page into a PDF file.

        Started with administrator rights on Windows, Chrome hands the page to a second copy without them and returns at
        once, and that copy can hang. `--do-not-de-elevate` keeps it in one process, which returns when the file is written.

        Args:
            browser: The path of the browser.
            page: The page to print.
            target: The PDF file to write, in a folder of its own.

        Raises:
            FileNotFoundError: The browser returned without writing the file.
        """
        subprocess.run([
            browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer", "--do-not-de-elevate",
            f"--user-data-dir={target.parent / target.stem}", f"--print-to-pdf={target}", page.as_uri()], stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=60)
        if not target.exists(): raise FileNotFoundError(f"{page.name} was not printed")

    def print_cards(self) -> int:
        """Prints the pocket card of every ready card into `Academy.pdf`, in order, with one bookmark per stage and card.

        Returns:
            The number of cards printed.
        """
        browser, writer, stages, ready = self._find_browser_(), PdfWriter(), {}, [card for card in self._cards_ if card["ready"]]
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for number, card in enumerate(ready):
                target = Path(folder) / f"{card['id']}.pdf"
                self._print_page_(browser, self._page_(card), target)
                pages = PdfReader(target).pages
                if len(pages) != 1: raise ValueError(f"The pocket card of {card['id']} takes {len(pages)} pages, it must fit in one")
                writer.add_page(pages[0])
                if card["stage"] not in stages: stages[card["stage"]] = writer.add_outline_item(title=card["stage"], page_number=number)
                writer.add_outline_item(title=card["title"], page_number=number, parent=stages[card["stage"]])
        # The links between cards point at files of this computer, which the phone does not have
        writer.remove_links()
        writer.add_metadata({"/Title": "Academy"})
        writer.write(self._folder_ / "Academy.pdf")
        return len(ready)

    @classmethod
    def run(cls) -> None:
        """Checks everything, stops on any problem, then prints the cards."""
        build = cls()
        problems = build.check_list() + build.check_loans()
        if problems: sys.exit("\n".join(problems))
        print(f"Academy Check: Completed ({len(build._cards_)} Cards)")
        print(f"Academy Print: Completed ({build.print_cards()} Cards)")

if __name__ == "__main__": BuildAPI.run()