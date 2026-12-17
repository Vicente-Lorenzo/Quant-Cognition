/* The card player: turns the screens of a page into a lesson, wires the questions and completes the pocket card.

   A page holds one <section data-screen="Name"> per screen. A question is a .question with one button per answer:
   data-hint on a wrong one, data-right on the right one. The pocket card (.pocket) gets its title, its stage and
   its links from the list of cards. */

const Card = {

    /** The card of this page, found by the name of the file. */
    current: CARDS.find(card => location.pathname.endsWith(`/${card.id}.html`)),

    /** Every screen of the page, in order. */
    screens: [...document.querySelectorAll("[data-screen]")],

    /** Shows one screen, by position, and marks it in the top bar. */
    show(position) {
        const target = Math.max(0, Math.min(position, Card.screens.length - 1));
        Card.position = target;
        Card.screens.forEach((screen, index) => { screen.hidden = index !== target; });
        document.querySelectorAll(".steps button").forEach((button, index) => {
            button.classList.toggle("past", index < target);
            if (index === target) button.setAttribute("aria-current", "step"); else button.removeAttribute("aria-current");
        });
        const [back, next] = document.querySelectorAll(".move button");
        back.style.visibility = target ? "visible" : "hidden";
        next.textContent = target === Card.screens.length - 1 ? "To the map" : `${Card.screens[target + 1].dataset.screen} →`;
        history.replaceState(null, "", `#${Card.screens[target].dataset.screen}`);
        scrollTo(0, 0);
    },

    /** Moves one screen forward, or back to the map after the last one. */
    advance() {
        if (Card.position === Card.screens.length - 1) location.href = `../Map.html#${Card.current.id}`;
        else Card.show(Card.position + 1);
    },

    /** Wires a question: a wrong answer gives its hint and another try, the right one closes the question. */
    ask(question) {
        const reply = Draw.element("p", {"class": "reply", "aria-live": "polite", "hidden": ""});
        const answers = [...question.querySelectorAll("button")];
        question.append(reply);
        for (const answer of answers) answer.addEventListener("click", () => {
            const right = "right" in answer.dataset;
            answer.classList.add(right ? "right" : "wrong");
            reply.hidden = false;
            reply.classList.toggle("done", right);
            reply.textContent = right ? answer.dataset.right : answer.dataset.hint;
            if (right) answers.forEach(other => { other.disabled = true; });
        });
    },

    /** Writes the title, the stage and the links on the pocket card. */
    complete(pocket) {
        const link = card => card.ready ? Draw.element("a", {"href": `${card.id}.html`}, card.title) : card.title;
        const line = (label, cards, none) => {
            const names = cards.flatMap((card, index) => index ? [" · ", link(card)] : [link(card)]);
            return Draw.element("p", {}, `${label}: `, ...(names.length ? names : [none]));
        };
        pocket.prepend(Draw.element("header", {}, Draw.element("h2", {}, Card.current.title), Draw.element("small", {}, Card.current.stage)));
        pocket.append(Draw.element("footer", {},
            line("Know first", Card.current.needs.map(id => CARDS.find(card => card.id === id)), "nothing, this is the start"),
            line("Leads to", CARDS.filter(card => card.needs.includes(Card.current.id)), "the end of the road")));
    },

    /** Builds the player around the screens of the page. */
    start() {
        document.title = Card.current.title;
        const steps = Draw.element("nav", {"class": "steps", "aria-label": "Screens"});
        Card.screens.forEach((screen, position) => {
            const button = Draw.element("button", {"type": "button"}, screen.dataset.screen);
            button.addEventListener("click", () => Card.show(position));
            steps.append(button);
            screen.classList.add("screen");
        });
        const back = Draw.element("button", {"type": "button"}, "← Back");
        const next = Draw.element("button", {"type": "button", "class": "next"});
        back.addEventListener("click", () => Card.show(Card.position - 1));
        next.addEventListener("click", Card.advance);
        const player = Draw.element("div", {"class": "player"},
            Draw.element("div", {"class": "bar"}, Draw.element("a", {"href": `../Map.html#${Card.current.id}`}, "← Map"), Draw.element("h1", {}, Card.current.title), steps),
            Draw.element("main", {}, ...Card.screens),
            Draw.element("div", {"class": "move"}, back, next));
        document.body.append(player);
        document.querySelectorAll(".question").forEach(Card.ask);
        document.querySelectorAll(".pocket").forEach(Card.complete);
        addEventListener("keydown", event => {
            if (event.target.matches("input") || event.altKey || event.ctrlKey || event.metaKey) return;
            if (event.key === "ArrowRight") Card.advance();
            if (event.key === "ArrowLeft") Card.show(Card.position - 1);
        });
        Card.show(Math.max(0, Card.screens.findIndex(screen => `#${screen.dataset.screen}` === location.hash)));
    }
};

Card.start();