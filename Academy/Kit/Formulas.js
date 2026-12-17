/* The calculations behind the pictures. Each one is checked against a separate calculation in Check.py. */

const Formulas = {

    /** Matches savers and projects at one interest rate, with the same amount for every loan.

        A saver lends at their own minimum rate or more; a project borrows at its own return or less.
        When there are too few savers, the best projects get the money first.

        savers: the minimum rate of each saver, in percent.
        projects: the return of each project, in percent.
        rate: the interest rate, in percent.
        amount: the size of each loan.

        Returns how many are willing to lend and to borrow, the loans made, and what they earn in a
        year: in total, for the savers and for the project owners. */
    matchLoans(savers, projects, rate, amount) {
        const lenders = savers.filter(minimum => minimum <= rate).length;
        const borrowers = projects.filter(earned => earned >= rate).length;
        const loans = Math.min(lenders, borrowers);
        const funded = [...projects].sort((one, other) => other - one).slice(0, loans);
        const total = funded.reduce((sum, earned) => sum + earned, 0) * amount / 100;
        const interest = loans * rate * amount / 100;
        return {"lenders": lenders, "borrowers": borrowers, "loans": loans, "total": total, "interest": interest, "profit": total - interest};
    }
};