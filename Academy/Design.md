# Academy — Design

Approved 2026-12-17. `Teaching.md` says how to teach it, the journal says where the course stands, and the list of cards says what is in it.

## Intent

A personal course on finance and economics, built one conversation at a time and kept as cards that can be opened again at any moment.

- **Who it is for:** one person, working on an equity derivatives (EQD) exotics desk, whose knowledge is uneven: some advanced pieces are known, some basic ones are missing.
- **Why:** to be a greater asset to the team, and to walk comfortably into interviews for jobs in this area.
- **The model:** lessons in the style of Brilliant — a problem first, something to move, an answer straight away. The reasons are in `Teaching.md`, under "How I learn".
- **Nothing here is final.** The course is a dialogue. The stages, the cards and their links follow the way of thinking of the moment, and change as it changes.

## Goals

1. Cover, over time, every product and business: equity and FICC (rates, credit, currencies, commodities), vanilla and exotic, plus the bank around them and the economy.
2. Build intuition with interactive pictures. Every card has at least one.
3. Show the big picture: every card tells where the idea came from, what to know first and what it leads to, and those links draw one map.
4. Check understanding in every session, and remember the level reached.

## Non-goals

- No cards written in advance. The order is set from the start; each card is written when its turn comes.
- No accounts, points or streaks, and nothing published online.
- No change to the trading framework. The only file touched outside this folder is `.gitignore`, which skips every `.html` file except the ones here.

## What would make it a failure

- Walls of text, or a picture that moves but teaches nothing.
- A wrong number or a wrong direction of risk. A false intuition is worse than none.
- Cards nobody discussed, piling up unread.
- Anything internal to the employer: clients, positions, term sheets, systems. Public knowledge and invented numbers only.

## A card

The sketch below is a later card, shown for the look. A card is a short lesson of five to seven screens, moved with the arrow keys or by clicking. It takes five to ten minutes.

| Screen | What it does |
|---|---|
| **Origin** | The problem someone had before this existed |
| **Guess** | A question before any explanation. A wrong answer gives a hint and another try |
| **Play** | The interactive picture, always with a goal ("match this quoted price"), starting from the simplest case |
| **Idea** | What it is: one sentence, one picture, and the formula with each part named |
| **Business** | Who buys it, who sells it, how the desk earns, what hurts the desk. Sources in small print |
| **Check** | Two or three questions with an answer straight away, plus one as an interviewer would ask it, which shows a model answer when asked |
| **Card** | The whole idea on one portrait page, readable on a phone: the picture, one sentence, the formula, who wants it, what hurts the desk, and the "know first" and "leads to" links. Up to 100 words. This is the page that is printed |

A card may merge or skip a screen when the topic needs it. `Guess`, `Play`, `Check` and `Card` are always there. The pocket card also has a line called "In my words", written by its owner.

```
┌ QUANTO FORWARD ─────────────────────── Equity · Play ┐
│  Goal: match a 5-year quanto forward of 97.0         │
│                                                      │
│   110 │ ╲__                                          │
│       │    ╲___                                      │
│   100 │ · · · ·╲___· · · ·  ordinary forward         │
│       │            ╲_●_                              │
│    90 │                ╲___                          │
│       └────────────────────                          │
│        -1       0   ▲    +1   correlation            │
│                                                      │
│  correlation ──────●───   +0.30                      │
│  asset vol   ───●──────   20%                        │
│  FX vol      ─●────────   10%                        │
│  FX quoted as EUR per 1 USD: up = stronger dollar    │
│                                                      │
│  ◄ Guess               3 / 7               Idea ►    │
└──────────────────────────────────────────────────────┘
```

Text rules: about 40 words on a screen, ordinary words for the explanation, exact industry terms for the concepts. English (US).

## The progression

Nine stages, from the base up. Each card uses only what came before it. Stages 1 to 3 give the economic and financial base; stages 4 to 8 broadly follow the order of *Exotic Options and Hybrids* (Bouzoubaa and Osseiran), widened to FICC; stage 9 puts it all together on a desk. The stages, the cards and their order are in `Kit/List.js`, and the map shows them.

## The folder

```
Academy/
├── Map.html      the big picture, and the page to open first
├── Cards/        one page per card, all in one folder, named after the card
├── Kit/          List.js      the stages, the cards, their links and levels
│                 Style.css    the shared look, on screen and on paper
│                 Card.js      turns the screens of a page into a lesson
│                 Draw.js      shapes, sliders, tabs and tooltips
│                 Formulas.js  the calculations behind the pictures
│                 Build.py     checks everything, then prints Academy.pdf
├── Teaching.md   how I learn, how the course adapts, how a session runs
├── Journal.md    what I know, what I miss, what was covered, what is next
├── Academy.pdf   the last screen of every card, for the phone
└── Design.md     this file
```

- **The list of cards** is the single record of each card. "Leads to" is the "needs" link read backwards, so it is never written twice. A card may stand alone.
- **The map** runs from the first stage on the left to the last on the right. Choosing a card lights the road that leads to it and what it opens; choosing a topic ("Interview", "Autocallables") lights every card it needs, back to the base.
- **The pictures of one card** live in its own page, so a card can change without touching another. What several cards use goes in `Kit`.
- **The origin** (the history, the problem it solved) is told on the card itself, since what came first in history is not always what must be known first.
- **The pages remember nothing.** Levels are set in the session, from the answers given there, and written to the list of cards.
- **After a change:** `python Academy/Kit/Build.py` checks the list and the formulas and prints the cards again.

## Constraints

- Works by double-clicking a file in Chrome or Edge, offline, with nothing installed and nothing downloaded. Pages opened this way cannot read other files or use script modules, so the list of cards is a plain script. `Build.py` is the exception: it uses the Python of this repository, Node and Chrome.
- The phone gets the PDF, which does not move. Interactive pictures need a computer.
- Every formula in the kit is checked against a separate calculation in Python before its card is shown. For the quanto forward, the closed form is compared with a simulation of the asset and the FX rate together, without the adjustment built in, so a wrong sign cannot pass.
- Every direction of risk on a card ("loses when correlation falls") is tested by moving that input. Every claim about the business carries a public source.
- FX is always quoted as payout currency per unit of asset currency, and the screen says so. With this convention a positive correlation lowers the quanto forward.
- Facts that date (market sizes, rules) carry a source and a year. Explanations and pictures are original, never copied from a book.
- The files read as the owner's own notes.
- The repository is taken as private (2026-12-16), so the journal and the levels are committed with the rest.
- New files are staged. Commits wait for approval.

## Approaches

| | Trade-off | |
|---|---|---|
| **A. Web pages, with a PDF copy** | Interactive and quick to change. The phone copy is static | **Chosen** (2026-12-16), because moving things is what builds intuition |
| B. LaTeX slides | Opens everywhere as a PDF, but nothing moves and each change is slower | |

PowerPoint (not found on this computer) and a page in the web app (it would mean changing the framework) were set aside earlier.