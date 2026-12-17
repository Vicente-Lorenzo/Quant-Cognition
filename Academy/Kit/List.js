/* The list of cards: the only place that holds the stages, the order, the links and the levels.

   To change the course, edit this file and nothing else:
   - move a card: move its line (the order of the lines is the order of the course)
   - move it to another stage: change `stage`
   - rename, split or add a stage: edit STAGES and the `stage` of its cards
   - link cards: `needs` names the cards to know first; "leads to" is read backwards from it

   A card: id (also the name of its page in Cards/), title, stage, question it answers, needs,
   level (0 Planned, 1 Seen, 2 Explained, 3 Applied, 4 Interview), reviewed (date), ready (its page exists). */

const LEVELS = ["Planned", "Seen", "Explained", "Applied", "Interview"];

const STAGES = [
    {"name": "Economy", "question": "Why does finance exist?"},
    {"name": "Markets", "question": "What is traded, and by whom?"},
    {"name": "Value", "question": "What is something worth today?"},
    {"name": "Forwards", "question": "How do you agree a price for later?"},
    {"name": "Options", "question": "What is a choice worth?"},
    {"name": "Volatility", "question": "How do you trade uncertainty itself?"},
    {"name": "Equity", "question": "How are equity exotics built?"},
    {"name": "FICC", "question": "How do the other desks do it?"},
    {"name": "Desk", "question": "How do you run the book?"}
];

/* A topic names the cards at its end. The map adds every card they need, back to the base. */
const TOPICS = [
    {"name": "Interview", "cards": ["TradingDesk", "PutCallParity", "VegaAndRho", "Skew", "Dispersion", "Autocallable", "PnLExplain"]},
    {"name": "Autocallables", "cards": ["AutocallableBook"]},
    {"name": "Volatility", "cards": ["Dispersion", "StochasticVolatility"]},
    {"name": "Quantos", "cards": ["QuantoOption", "DifferentialSwap", "QuantoCDS"]},
    {"name": "Rates", "cards": ["ConstantMaturitySwap", "CallableProducts"]},
    {"name": "Credit", "cards": ["CreditIndicesAndTranches", "QuantoCDS"]},
    {"name": "Currencies", "cards": ["TargetRedemptionForward"]},
    {"name": "Commodities", "cards": ["CommoditySpreadOptions"]}
];

const CARDS = [
    {"id": "WhyFinanceExists", "title": "Why Finance Exists", "stage": "Economy", "question": "Why do people lend and borrow at all?", "needs": [], "level": 0, "reviewed": "", "ready": true},
    {"id": "Interest", "title": "Interest and Compounding", "stage": "Economy", "question": "How does money grow with time?", "needs": ["WhyFinanceExists"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Inflation", "title": "Inflation", "stage": "Economy", "question": "Why does the same money buy less later?", "needs": ["Interest"], "level": 0, "reviewed": "", "ready": false},
    {"id": "CentralBanks", "title": "Central Banks", "stage": "Economy", "question": "Who sets the price of money?", "needs": ["Interest", "Inflation"], "level": 0, "reviewed": "", "ready": false},
    {"id": "EconomicCycle", "title": "The Economic Cycle", "stage": "Economy", "question": "Why does the economy speed up and slow down?", "needs": ["CentralBanks"], "level": 0, "reviewed": "", "ready": false},
    {"id": "ExchangeRates", "title": "Exchange Rates", "stage": "Economy", "question": "What decides the price of one currency in another?", "needs": ["Inflation", "CentralBanks"], "level": 0, "reviewed": "", "ready": false},
    {"id": "FinancialCrises", "title": "Financial Crises", "stage": "Economy", "question": "Why does the system break from time to time?", "needs": ["WhyFinanceExists", "EconomicCycle"], "level": 0, "reviewed": "", "ready": false},

    {"id": "Shares", "title": "Shares", "stage": "Markets", "question": "What do you own when you own a share?", "needs": ["WhyFinanceExists"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Bonds", "title": "Bonds", "stage": "Markets", "question": "What is a loan that can be traded?", "needs": ["Interest"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Currencies", "title": "Currencies", "stage": "Markets", "question": "Who trades currencies, and why?", "needs": ["ExchangeRates"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Commodities", "title": "Commodities", "stage": "Markets", "question": "What changes when the thing traded is physical?", "needs": ["WhyFinanceExists"], "level": 0, "reviewed": "", "ready": false},
    {"id": "IndicesAndFunds", "title": "Indices and Funds", "stage": "Markets", "question": "How do you buy a whole market at once?", "needs": ["Shares"], "level": 0, "reviewed": "", "ready": false},
    {"id": "ExchangeAndOTC", "title": "Exchange and OTC", "stage": "Markets", "question": "Where does a trade take place?", "needs": ["Shares", "Bonds"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Clearing", "title": "Clearing and Collateral", "stage": "Markets", "question": "What if the other side cannot pay?", "needs": ["FinancialCrises", "ExchangeAndOTC"], "level": 0, "reviewed": "", "ready": false},
    {"id": "BuySideAndSellSide", "title": "Buy Side and Sell Side", "stage": "Markets", "question": "Who needs these markets, and who serves them?", "needs": ["IndicesAndFunds", "ExchangeAndOTC"], "level": 0, "reviewed": "", "ready": false},
    {"id": "InvestmentBank", "title": "Inside an Investment Bank", "stage": "Markets", "question": "Who does what on a trading floor?", "needs": ["BuySideAndSellSide"], "level": 0, "reviewed": "", "ready": false},
    {"id": "TradingDesk", "title": "How a Trading Desk Earns", "stage": "Markets", "question": "Where does the P&L come from?", "needs": ["InvestmentBank"], "level": 0, "reviewed": "", "ready": false},

    {"id": "PresentValue", "title": "Present Value", "stage": "Value", "question": "What is money later worth today?", "needs": ["Interest"], "level": 0, "reviewed": "", "ready": false},
    {"id": "BondPriceAndYield", "title": "Bond Price and Yield", "stage": "Value", "question": "Why do bond prices fall when yields rise?", "needs": ["Bonds", "PresentValue"], "level": 0, "reviewed": "", "ready": false},
    {"id": "YieldCurve", "title": "The Yield Curve", "stage": "Value", "question": "Why do different maturities pay different rates?", "needs": ["CentralBanks", "BondPriceAndYield"], "level": 0, "reviewed": "", "ready": false},
    {"id": "RiskAndReturn", "title": "Risk and Return", "stage": "Value", "question": "Why should risk be paid for?", "needs": ["Shares", "PresentValue"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Diversification", "title": "Diversification", "stage": "Value", "question": "Why is a mix safer than its parts?", "needs": ["IndicesAndFunds", "RiskAndReturn"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Arbitrage", "title": "Arbitrage", "stage": "Value", "question": "Why must two identical things cost the same?", "needs": ["TradingDesk", "PresentValue"], "level": 0, "reviewed": "", "ready": false},

    {"id": "Forward", "title": "Forward", "stage": "Forwards", "question": "What is a fair price agreed today for later?", "needs": ["Arbitrage"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Dividends", "title": "Dividends", "stage": "Forwards", "question": "What happens to the forward when a share pays out?", "needs": ["Shares", "Forward"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Repo", "title": "Repo and Short Selling", "stage": "Forwards", "question": "How do you sell something you do not own?", "needs": ["Clearing", "Forward"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Futures", "title": "Futures and Margin", "stage": "Forwards", "question": "How can strangers trade forwards safely?", "needs": ["Clearing", "Forward"], "level": 0, "reviewed": "", "ready": false},
    {"id": "FXForward", "title": "FX Forward", "stage": "Forwards", "question": "Why do two interest rates set the forward?", "needs": ["Currencies", "Forward"], "level": 0, "reviewed": "", "ready": false},
    {"id": "CommodityCurves", "title": "Commodity Curves", "stage": "Forwards", "question": "Why can oil for later cost more, or less, than oil today?", "needs": ["Commodities", "Futures"], "level": 0, "reviewed": "", "ready": false},
    {"id": "InterestRateSwap", "title": "Interest Rate Swap", "stage": "Forwards", "question": "How do you swap a floating rate for a fixed one?", "needs": ["YieldCurve", "Forward"], "level": 0, "reviewed": "", "ready": false},
    {"id": "EquitySwap", "title": "Equity Swap", "stage": "Forwards", "question": "How do you own the return without owning the share?", "needs": ["Dividends", "Repo", "InterestRateSwap"], "level": 0, "reviewed": "", "ready": false},
    {"id": "CreditDefaultSwap", "title": "Credit Default Swap", "stage": "Forwards", "question": "How do you insure a bond?", "needs": ["Clearing", "BondPriceAndYield"], "level": 0, "reviewed": "", "ready": false},

    {"id": "CallsAndPuts", "title": "Calls and Puts", "stage": "Options", "question": "What is the right, without the duty, worth?", "needs": ["Forward"], "level": 0, "reviewed": "", "ready": false},
    {"id": "PutCallParity", "title": "Put-Call Parity", "stage": "Options", "question": "Why are calls, puts and forwards one family?", "needs": ["Arbitrage", "CallsAndPuts"], "level": 0, "reviewed": "", "ready": false},
    {"id": "OptionStrategies", "title": "Option Strategies", "stage": "Options", "question": "How do you build the payoff you want?", "needs": ["PutCallParity"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Replication", "title": "Replication", "stage": "Options", "question": "How can a share and a loan copy an option?", "needs": ["PutCallParity"], "level": 0, "reviewed": "", "ready": false},
    {"id": "BlackScholes", "title": "Black-Scholes", "stage": "Options", "question": "What if the copy is adjusted all the time?", "needs": ["RiskAndReturn", "Replication"], "level": 0, "reviewed": "", "ready": false},
    {"id": "DeltaHedging", "title": "Delta Hedging", "stage": "Options", "question": "How does a trader stay neutral when the share moves?", "needs": ["TradingDesk", "BlackScholes"], "level": 0, "reviewed": "", "ready": false},
    {"id": "GammaAndTheta", "title": "Gamma and Theta", "stage": "Options", "question": "Why does convexity cost money every day?", "needs": ["DeltaHedging"], "level": 0, "reviewed": "", "ready": false},
    {"id": "VegaAndRho", "title": "Vega and Rho", "stage": "Options", "question": "What if volatility or interest rates move?", "needs": ["DeltaHedging"], "level": 0, "reviewed": "", "ready": false},

    {"id": "RealizedAndImplied", "title": "Realized and Implied Vol", "stage": "Volatility", "question": "What is an option trader really betting on?", "needs": ["GammaAndTheta", "VegaAndRho"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Skew", "title": "Skew", "stage": "Volatility", "question": "Why do low strikes trade at a higher volatility?", "needs": ["OptionStrategies", "RealizedAndImplied"], "level": 0, "reviewed": "", "ready": false},
    {"id": "VolatilitySurface", "title": "Term Structure and Surface", "stage": "Volatility", "question": "How does volatility change with strike and maturity?", "needs": ["Skew"], "level": 0, "reviewed": "", "ready": false},
    {"id": "VarianceSwap", "title": "Variance Swap", "stage": "Volatility", "question": "How do you trade volatility on its own?", "needs": ["VolatilitySurface"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Correlation", "title": "Correlation", "stage": "Volatility", "question": "What if two things move together?", "needs": ["Diversification", "RealizedAndImplied"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Dispersion", "title": "Dispersion", "stage": "Volatility", "question": "How do you trade the gap between an index and its shares?", "needs": ["IndicesAndFunds", "VarianceSwap", "Correlation"], "level": 0, "reviewed": "", "ready": false},

    {"id": "StructuredNotes", "title": "Structured Notes", "stage": "Equity", "question": "How do you put an option inside an investment?", "needs": ["BondPriceAndYield", "OptionStrategies"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Digital", "title": "Digital", "stage": "Equity", "question": "What is a yes-or-no payoff worth?", "needs": ["OptionStrategies", "Skew"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Barrier", "title": "Barrier", "stage": "Equity", "question": "What if an option can switch on or off?", "needs": ["VolatilitySurface", "Digital"], "level": 0, "reviewed": "", "ready": false},
    {"id": "ReverseConvertible", "title": "Reverse Convertible", "stage": "Equity", "question": "How can a note pay a high coupon?", "needs": ["StructuredNotes", "Barrier"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Autocallable", "title": "Autocallable", "stage": "Equity", "question": "Why can this note end early?", "needs": ["Digital", "ReverseConvertible"], "level": 0, "reviewed": "", "ready": false},
    {"id": "WorstOf", "title": "Worst-Of", "stage": "Equity", "question": "What if the payoff follows the weakest share?", "needs": ["Correlation", "Autocallable"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Asian", "title": "Asian", "stage": "Equity", "question": "Why pay on an average?", "needs": ["RealizedAndImplied", "StructuredNotes"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Cliquet", "title": "Cliquet", "stage": "Equity", "question": "How do you lock in gains along the way?", "needs": ["VolatilitySurface", "StructuredNotes"], "level": 0, "reviewed": "", "ready": false},
    {"id": "QuantoForward", "title": "Composite and Quanto Forward", "stage": "Equity", "question": "What if the payoff is in another currency?", "needs": ["FXForward", "Correlation"], "level": 0, "reviewed": "", "ready": false},
    {"id": "QuantoOption", "title": "Quanto Option", "stage": "Equity", "question": "How does the currency change an option?", "needs": ["BlackScholes", "QuantoForward"], "level": 0, "reviewed": "", "ready": false},

    {"id": "CapsAndFloors", "title": "Caps and Floors", "stage": "FICC", "question": "How do you limit a floating rate?", "needs": ["InterestRateSwap", "BlackScholes"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Swaption", "title": "Swaption", "stage": "FICC", "question": "What is the right to enter a swap worth?", "needs": ["CapsAndFloors"], "level": 0, "reviewed": "", "ready": false},
    {"id": "ConstantMaturitySwap", "title": "Constant Maturity Swap", "stage": "FICC", "question": "What if the floating leg follows a long rate?", "needs": ["Skew", "Swaption"], "level": 0, "reviewed": "", "ready": false},
    {"id": "CallableProducts", "title": "Callable Products", "stage": "FICC", "question": "What if the issuer can repay early?", "needs": ["StructuredNotes", "Swaption"], "level": 0, "reviewed": "", "ready": false},
    {"id": "DifferentialSwap", "title": "Differential Swap", "stage": "FICC", "question": "What if one rate is paid in another currency?", "needs": ["InterestRateSwap", "QuantoForward"], "level": 0, "reviewed": "", "ready": false},
    {"id": "CreditIndicesAndTranches", "title": "Credit Indices and Tranches", "stage": "FICC", "question": "How do you slice the risk of many companies?", "needs": ["CreditDefaultSwap", "Correlation"], "level": 0, "reviewed": "", "ready": false},
    {"id": "QuantoCDS", "title": "Quanto CDS", "stage": "FICC", "question": "What if a default moves the currency too?", "needs": ["CreditDefaultSwap", "QuantoForward"], "level": 0, "reviewed": "", "ready": false},
    {"id": "FXRiskReversal", "title": "FX Risk Reversal", "stage": "FICC", "question": "Which way does the currency market lean?", "needs": ["FXForward", "Skew"], "level": 0, "reviewed": "", "ready": false},
    {"id": "TouchOptions", "title": "Touch Options", "stage": "FICC", "question": "What if the price only has to touch a level?", "needs": ["Barrier", "FXRiskReversal"], "level": 0, "reviewed": "", "ready": false},
    {"id": "TargetRedemptionForward", "title": "Target Redemption Forward", "stage": "FICC", "question": "What if the gains stop at a target but the losses do not?", "needs": ["TouchOptions"], "level": 0, "reviewed": "", "ready": false},
    {"id": "CommoditySpreadOptions", "title": "Commodity Spread Options", "stage": "FICC", "question": "How do you trade the gap between two prices?", "needs": ["CommodityCurves", "BlackScholes", "Correlation"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Hybrids", "title": "Hybrids", "stage": "FICC", "question": "What if one payoff mixes asset classes?", "needs": ["QuantoOption", "Swaption"], "level": 0, "reviewed": "", "ready": false},

    {"id": "PnLExplain", "title": "P&L Explain", "stage": "Desk", "question": "Why did the book make or lose money today?", "needs": ["GammaAndTheta", "VegaAndRho"], "level": 0, "reviewed": "", "ready": false},
    {"id": "AutocallableBook", "title": "Hedging an Autocallable Book", "stage": "Desk", "question": "What does the desk really hold after selling them?", "needs": ["Dividends", "WorstOf", "PnLExplain"], "level": 0, "reviewed": "", "ready": false},
    {"id": "PinAndGapRisk", "title": "Pin and Gap Risk", "stage": "Desk", "question": "What if the price sits on the strike, or jumps past it?", "needs": ["Barrier", "PnLExplain"], "level": 0, "reviewed": "", "ready": false},
    {"id": "Funding", "title": "Funding", "stage": "Desk", "question": "What does the money behind the book cost?", "needs": ["Repo", "StructuredNotes"], "level": 0, "reviewed": "", "ready": false},
    {"id": "LocalVolatility", "title": "Local Volatility", "stage": "Desk", "question": "How do you fit every vanilla price at once?", "needs": ["VolatilitySurface", "Barrier"], "level": 0, "reviewed": "", "ready": false},
    {"id": "StochasticVolatility", "title": "Stochastic Volatility", "stage": "Desk", "question": "What if volatility itself moves at random?", "needs": ["Cliquet", "LocalVolatility"], "level": 0, "reviewed": "", "ready": false},
    {"id": "XVA", "title": "XVA", "stage": "Desk", "question": "What do default, funding and capital add to a price?", "needs": ["Clearing", "CreditDefaultSwap", "Funding"], "level": 0, "reviewed": "", "ready": false},
    {"id": "CapitalAndRegulation", "title": "Capital and Regulation", "stage": "Desk", "question": "Why can a good trade be too expensive to hold?", "needs": ["FinancialCrises", "XVA"], "level": 0, "reviewed": "", "ready": false},
    {"id": "FamousLosses", "title": "Famous Losses", "stage": "Desk", "question": "How did other desks lose billions?", "needs": ["AutocallableBook", "PinAndGapRisk", "CapitalAndRegulation"], "level": 0, "reviewed": "", "ready": false}
];