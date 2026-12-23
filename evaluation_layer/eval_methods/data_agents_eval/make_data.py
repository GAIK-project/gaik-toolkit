"""Write the invented company data and the 58 questions with their reference answers.

    python make_data.py

The company, its customers and the feedback are invented. The same seed always gives the same
files. The numbers in the reference answers are calculated here from the generated rows, not by
the agents; the key facts about the feedback were written by hand together with the comments.
"""

# ruff: noqa: E501
from __future__ import annotations

import csv
import json
import random
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"

CUSTOMERS = [
    # name, city, region, customer_type, customer_since, share of the orders
    ("Aurora Cabins", "Rovaniemi", "North", "rental company", "2019-04-02", 14),
    ("Lakeside Rentals", "Oulu", "North", "rental company", "2021-09-15", 8),
    ("Polar Gear Shop", "Kemi", "North", "shop", "2020-01-20", 9),
    ("Tundra Tours", "Sodankyla", "North", "tour operator", "2023-05-11", 5),
    ("Harbour Outdoor", "Helsinki", "South", "shop", "2018-03-08", 18),
    ("City Trekkers", "Espoo", "South", "shop", "2022-02-17", 10),
    ("Birch and Boot", "Lahti", "South", "shop", "2020-10-05", 7),
    ("Island Adventures", "Porvoo", "South", "tour operator", "2021-06-23", 6),
    ("West Coast Camping", "Turku", "West", "rental company", "2019-11-30", 9),
    ("Archipelago Store", "Naantali", "West", "shop", "2024-01-12", 6),
    ("Forest School Pori", "Pori", "West", "school", "2023-08-28", 4),
    ("Meadow Scouts", "Rauma", "West", "school", "2025-11-03", 0),  # no orders
]

PRODUCTS = [
    # name, category, list_price, launched_on, share of the order lines
    ("Fell Tent 2", "tents", "289.00", "2023-03-01", 14),
    ("Fell Tent 4", "tents", "429.00", "2023-03-01", 7),
    ("Trail Pack 40", "backpacks", "139.00", "2022-02-15", 13),
    ("Day Pack 20", "backpacks", "69.00", "2021-04-10", 12),
    ("Ridge Jacket", "clothing", "179.00", "2024-08-20", 11),
    ("Summit Boots", "footwear", "199.00", "2025-09-01", 6),
    ("Storm Stove", "cooking", "84.90", "2022-05-05", 11),
    ("Beam Headlamp", "lighting", "39.90", "2021-10-01", 16),
    ("Winter Sleeping Bag", "sleeping", "219.00", "2022-09-12", 10),
]

CANCEL_REASONS = [
    "The tent they wanted was out of stock",
    "No stock left in the size they needed",
    "We had run out and could not say when more would arrive",
    "Sleeping bags sold out, customer did not want to wait for the next batch",
    "Item not available before their season started",
    "Customer pressed the button twice, same order came in two times",
    "Ordered by accident",
    "Duplicate of an earlier order",
    "Found the same products cheaper elsewhere",
]

# product, customer, date, rating (1-5), comment
FEEDBACK = [
    (
        "Fell Tent 2",
        "Aurora Cabins",
        "2025-02-14",
        2,
        "Water came in along the seams on the first rainy night. Guests woke up with wet bags.",
    ),
    (
        "Fell Tent 2",
        "West Coast Camping",
        "2025-04-22",
        2,
        "Seams drip after an hour of heavy rain. We had to tape them ourselves.",
    ),
    (
        "Fell Tent 2",
        "Harbour Outdoor",
        "2025-05-19",
        3,
        "Two buyers returned theirs because the floor seam let water through.",
    ),
    (
        "Fell Tent 2",
        "Tundra Tours",
        "2025-06-30",
        2,
        "Not dry inside in proper rain, the stitching is the weak spot.",
    ),
    (
        "Fell Tent 2",
        "City Trekkers",
        "2025-06-11",
        3,
        "The door zip gets stuck halfway almost every time.",
    ),
    (
        "Fell Tent 2",
        "Lakeside Rentals",
        "2025-07-08",
        2,
        "Zip came apart on three of our ten tents during the summer.",
    ),
    (
        "Fell Tent 2",
        "Island Adventures",
        "2025-08-03",
        3,
        "Zipper teeth no longer close after a few weeks by the sea.",
    ),
    (
        "Fell Tent 2",
        "Birch and Boot",
        "2025-05-02",
        5,
        "So light that customers think the bag is empty. Easy to sell.",
    ),
    (
        "Fell Tent 2",
        "Polar Gear Shop",
        "2025-07-21",
        4,
        "Weighs next to nothing and is up in five minutes, even alone.",
    ),
    (
        "Fell Tent 2",
        "Archipelago Store",
        "2025-09-12",
        4,
        "Beginners manage to pitch it without reading the instructions.",
    ),
    (
        "Trail Pack 40",
        "Harbour Outdoor",
        "2025-03-05",
        2,
        "The straps dig into the shoulders once the bag weighs over ten kilos.",
    ),
    (
        "Trail Pack 40",
        "Tundra Tours",
        "2025-07-02",
        2,
        "Our guides got sore shoulders on day two. Needs more padding.",
    ),
    (
        "Trail Pack 40",
        "City Trekkers",
        "2025-08-15",
        3,
        "Fine for a short walk, painful on the shoulders on a long one.",
    ),
    (
        "Trail Pack 40",
        "Forest School Pori",
        "2025-09-26",
        4,
        "Plenty of pockets, the pupils find their things quickly.",
    ),
    (
        "Trail Pack 40",
        "Birch and Boot",
        "2025-06-06",
        4,
        "Buyers like how many separate compartments there are.",
    ),
    (
        "Ridge Jacket",
        "Harbour Outdoor",
        "2025-01-28",
        3,
        "Medium fits like a small. We now tell everyone to go one size up.",
    ),
    (
        "Ridge Jacket",
        "Polar Gear Shop",
        "2025-02-20",
        3,
        "Tight across the shoulders, most people swap to a bigger size.",
    ),
    (
        "Ridge Jacket",
        "Birch and Boot",
        "2025-10-09",
        3,
        "Half of the exchanges are people who took their normal size and could not close it.",
    ),
    (
        "Ridge Jacket",
        "Tundra Tours",
        "2025-09-18",
        5,
        "Stood in sleet for six hours and stayed completely dry.",
    ),
    (
        "Ridge Jacket",
        "Island Adventures",
        "2025-10-21",
        5,
        "Keeps spray and rain out on the boat. Best jacket we have used.",
    ),
    (
        "Storm Stove",
        "Tundra Tours",
        "2025-03-17",
        1,
        "A large flame shot up when we lit it and singed a glove. Someone could get hurt.",
    ),
    (
        "Storm Stove",
        "Forest School Pori",
        "2025-05-28",
        1,
        "We smelled gas at the hose connection and stopped using it with the children.",
    ),
    (
        "Storm Stove",
        "Aurora Cabins",
        "2025-01-16",
        2,
        "Goes out as soon as there is a breeze, in spite of the name.",
    ),
    (
        "Storm Stove",
        "Lakeside Rentals",
        "2025-11-12",
        2,
        "Takes for ever to boil water when it is below zero.",
    ),
    (
        "Storm Stove",
        "Island Adventures",
        "2025-06-18",
        2,
        "On the open shore the wind blew it out again and again.",
    ),
    (
        "Storm Stove",
        "City Trekkers",
        "2025-04-08",
        4,
        "Folds so small that it goes in a jacket pocket.",
    ),
    (
        "Beam Headlamp",
        "Aurora Cabins",
        "2025-01-09",
        2,
        "Dead after one hour outside at minus twenty.",
    ),
    (
        "Beam Headlamp",
        "Tundra Tours",
        "2025-02-03",
        2,
        "The charge does not last through an evening tour in winter.",
    ),
    (
        "Beam Headlamp",
        "Polar Gear Shop",
        "2025-12-04",
        3,
        "In cold weather people come back asking for a spare battery.",
    ),
    (
        "Beam Headlamp",
        "Meadow Scouts",
        "2025-11-20",
        5,
        "Lights up the whole forest path. We borrowed one and want our own.",
    ),
    ("Beam Headlamp", "Archipelago Store", "2025-10-30", 5, "Really bright for the price."),
    (
        "Winter Sleeping Bag",
        "Aurora Cabins",
        "2025-01-22",
        5,
        "Guests slept warm at minus twenty five.",
    ),
    (
        "Winter Sleeping Bag",
        "Tundra Tours",
        "2025-02-27",
        5,
        "Nobody was cold, even in an unheated hut.",
    ),
    (
        "Winter Sleeping Bag",
        "Lakeside Rentals",
        "2025-03-11",
        4,
        "Very cosy, but it takes up half of a backpack.",
    ),
    (
        "Winter Sleeping Bag",
        "Forest School Pori",
        "2025-10-15",
        4,
        "Warm enough for the children. Too bulky for them to carry far.",
    ),
    (
        "Day Pack 20",
        "Harbour Outdoor",
        "2025-05-07",
        4,
        "Nice colours, sells well to students. The parcel came nine days late, though.",
    ),
    (
        "Day Pack 20",
        "City Trekkers",
        "2025-08-27",
        4,
        "Good simple bag. We waited two weeks longer than promised.",
    ),
    (
        "Fell Tent 4",
        "West Coast Camping",
        "2025-07-15",
        4,
        "Roomy for a family. It arrived after our season opening, which cost us bookings.",
    ),
    (
        "Fell Tent 4",
        "Lakeside Rentals",
        "2025-08-19",
        5,
        "Families love the space and the big porch.",
    ),
]


def make_rows() -> dict[str, list[dict]]:
    rng = random.Random(2025)
    customers = [
        dict(
            zip(
                ("customer_id", "name", "city", "region", "customer_type", "customer_since"),
                (i, *c[:5]),
            )
        )
        for i, c in enumerate(CUSTOMERS, 1)
    ]
    products = [
        dict(zip(("product_id", "name", "category", "list_price_eur", "launched_on"), (i, *p[:4])))
        for i, p in enumerate(PRODUCTS, 1)
    ]
    # More orders in spring and summer than in winter.
    month_weight = [5, 6, 9, 11, 14, 16, 13, 10, 8, 6, 7, 9]
    orders, lines = [], []
    days = sorted(
        date(2025, m, rng.randint(1, 28)) for m in rng.choices(range(1, 13), month_weight, k=140)
    )
    cancelled = dict(zip(rng.sample(range(140), len(CANCEL_REASONS)), CANCEL_REASONS))
    for i, day in enumerate(days):
        customer = rng.choices(range(1, 13), [c[5] for c in CUSTOMERS])[0]
        orders.append(
            {
                "order_id": 1001 + i,
                "customer_id": customer,
                "order_date": day.isoformat(),
                "status": "cancelled" if i in cancelled else "delivered",
                "delivered_on": ""
                if i in cancelled
                else (day + timedelta(rng.randint(2, 12))).isoformat(),
                "cancel_reason": cancelled.get(i, ""),
            }
        )
        on_sale = [n for n, p in enumerate(PRODUCTS) if p[3] <= day.isoformat()]
        weights = [PRODUCTS[n][4] for n in on_sale]
        chosen = sorted({rng.choices(on_sale, weights)[0] for _ in range(rng.randint(1, 4))})
        for n in chosen:
            lines.append(
                {
                    "order_id": 1001 + i,
                    "product_id": n + 1,
                    "quantity": rng.randint(1, 8),
                    "unit_price_eur": PRODUCTS[n][2],
                }
            )
    product_id = {p["name"]: p["product_id"] for p in products}
    customer_id = {c["name"]: c["customer_id"] for c in customers}
    feedback = [
        {
            "feedback_id": i,
            "customer_id": customer_id[c],
            "product_id": product_id[p],
            "feedback_date": d,
            "rating": r,
            "comment": text,
        }
        for i, (p, c, d, r, text) in enumerate(sorted(FEEDBACK, key=lambda f: f[2]), 1)
    ]
    return {
        "customers": customers,
        "products": products,
        "orders": orders,
        "order_lines": lines,
        "feedback": feedback,
    }


def first(counter: dict, what: str) -> tuple:
    """The largest entry, which must be a clear winner or the question has two answers."""
    top = sorted(counter.items(), key=lambda kv: -kv[1])[:2]
    assert len(top) == 1 or top[0][1] > top[1][1], f"tie: {what} {top}"
    return top[0]


def make_questions(t: dict[str, list[dict]]) -> list[dict]:
    customer = {c["customer_id"]: c for c in t["customers"]}
    product = {p["product_id"]: p for p in t["products"]}
    order = {o["order_id"]: o for o in t["orders"]}
    delivered = [o for o in t["orders"] if o["status"] == "delivered"]
    cancelled = [o for o in t["orders"] if o["status"] == "cancelled"]
    sold = [(order[x["order_id"]], x) for x in t["order_lines"]]
    sold = [(o, x) for o, x in sold if o["status"] == "delivered"]

    def total(key) -> dict:
        sums: dict = defaultdict(float)
        for o, x in sold:
            sums[key(o, x)] += x["quantity"] * float(x["unit_price_eur"])
        return {k: round(v, 2) for k, v in sums.items()}

    def eur(x: float) -> str:
        return f"{x:,.2f} euros"

    march = Counter(
        customer[o["customer_id"]]["name"] for o in t["orders"] if o["order_date"][5:7] == "03"
    )
    march_top = first(march, "March orders")
    units: dict = defaultdict(int)
    for _, x in sold:
        units[product[x["product_id"]]["name"]] += x["quantity"]
    unit_top = first(units, "units")
    year = total(lambda o, x: "2025")["2025"]
    month = total(lambda o, x: int(o["order_date"][5:7]))
    names = "January February March April May June July August September October November December".split()
    month_top = first(month, "month")
    ratings: dict = defaultdict(list)
    for f in t["feedback"]:
        ratings[product[f["product_id"]]["name"]].append(f["rating"])
    mean = {k: sum(v) / len(v) for k, v in ratings.items()}
    worst = first({k: -v for k, v in mean.items()}, "lowest rating")[0]
    assert worst == "Storm Stove"
    days = [
        (date.fromisoformat(o["delivered_on"]) - date.fromisoformat(o["order_date"])).days
        for o in delivered
    ]
    mean_days = sum(days) / len(days)
    region = total(lambda o, x: customer[o["customer_id"]]["region"])
    region_orders = Counter(customer[o["customer_id"]]["region"] for o in delivered)
    by_customer = total(lambda o, x: customer[o["customer_id"]]["name"])
    in_region = {
        r: first(
            {c["name"]: by_customer.get(c["name"], 0) for c in t["customers"] if c["region"] == r},
            r,
        )
        for r in ("North", "South")
    }
    quarter = total(lambda o, x: (int(o["order_date"][5:7]) + 2) // 3)
    q_top = first(quarter, "quarter")
    category = total(lambda o, x: product[x["product_id"]]["category"])
    ranked = sorted(category.items(), key=lambda kv: -kv[1])
    order_top = first(total(lambda o, x: o["order_id"]), "order value")
    kind = total(lambda o, x: customer[o["customer_id"]]["customer_type"])
    kind_orders = Counter(customer[o["customer_id"]]["customer_type"] for o in delivered)
    customer_orders = Counter(customer[o["customer_id"]]["name"] for o in delivered)
    aurora_orders = sum(customer[o["customer_id"]]["name"] == "Aurora Cabins" for o in delivered)
    aurora = by_customer["Aurora Cabins"]

    def q(
        id_: str,
        kind: str,
        question: str,
        answer: str | None,
        facts: list[str],
        wrong: str,
        incomplete: str | None = None,
        value: str | None = None,
    ) -> dict:
        return {
            "id": id_, "type": kind, "question": question, "answer": answer, "key_facts": facts,
            "value": value, "wrong_answer": wrong, "incomplete_answer": incomplete,
        }  # fmt: skip

    def fact(id_: str, question: str, answer: str, value: str, wrong: str) -> dict:
        return q(id_, "short fact", question, answer, [answer], wrong, value=value)

    def longer(id_: str, question: str, facts: list[str], wrong: str) -> dict:
        return q(
            id_,
            "longer answer",
            question,
            " ".join(facts),
            facts,
            wrong,
            " ".join(facts[:-1]) or None,
        )

    def unknown(id_: str, question: str, wrong: str) -> dict:
        return q(id_, "no answer in the data", question, None, [], wrong)

    return [
        fact("F01", "How many customers do we have in the North region?", "There are 4 customers in the North region.", "4", "There are 7 customers in the North region."),
        fact("F02", "Which customer placed the most orders in March 2025, and how many?", f"{march_top[0]} placed the most orders in March 2025: {march_top[1]}.", march_top[0], "Meadow Scouts placed the most orders in March 2025: 19."),
        fact("F03", "What is the total sales value of all orders that were placed in 2025 and have been delivered?", f"The total sales value of the delivered orders placed in 2025 is {eur(year)}.", f"{year:.2f}", f"The total sales value of the delivered orders placed in 2025 is {eur(year * 1.2)}."),
        fact("F04", "Which product sold the most units in delivered orders, and how many units?", f"{unit_top[0]} sold the most units in delivered orders: {unit_top[1]}.", str(unit_top[1]), f"Summit Boots sold the most units in delivered orders: {unit_top[1] + 55}."),
        fact("F05", "How many orders were cancelled?", f"{len(cancelled)} orders were cancelled.", str(len(cancelled)), f"{len(cancelled) + 8} orders were cancelled."),
        fact("F06", "What is the average feedback rating of the Fell Tent 2?", f"The average rating of the Fell Tent 2 is {mean['Fell Tent 2']:.1f}.", f"{mean['Fell Tent 2']:.1f}", "The average rating of the Fell Tent 2 is 4.6."),
        fact("F07", "What is our most expensive product and what is its list price?", "The most expensive product is the Fell Tent 4, with a list price of 429 euros.", "429", "The most expensive product is the Winter Sleeping Bag, with a list price of 519 euros."),
        fact("F08", "In which month of 2025 was the sales value of delivered orders highest, by order date?", f"{names[month_top[0] - 1]} had the highest sales value of delivered orders, {eur(month_top[1])}.", f"{month_top[1]:.2f}", f"January had the highest sales value of delivered orders, {eur(month_top[1] * 1.5)}."),
        fact("F09", "How many days did it take on average from order to delivery?", f"It took {mean_days:.1f} days on average from order to delivery.", f"{mean_days:.1f}", f"It took {mean_days + 6:.1f} days on average from order to delivery."),
        fact("F10", "Which customers have never placed an order?", "Meadow Scouts is the only customer that has never placed an order.", "Meadow Scouts", "Harbour Outdoor and Tundra Tours have never placed an order."),
        longer("L01", "Summarise what customers complain about in the Fell Tent 2.", ["Water leaks in through the seams in rain.", "The zips get stuck, break or stop closing."], "Customers complain that the Fell Tent 2 is too heavy to carry and that the poles snap in the wind."),
        longer("L02", "What do customers like about the Fell Tent 2?", ["It is very light.", "It is quick and easy to pitch."], "Customers like that the Fell Tent 2 stays warm in winter and that it comes with a free repair kit."),
        longer("L03", "Compare the North and South regions for orders placed in 2025: the sales value of delivered orders, the number of delivered orders, and the customer with the highest sales value in each region.", [f"North: {eur(region['North'])} from {region_orders['North']} delivered orders.", f"South: {eur(region['South'])} from {region_orders['South']} delivered orders.", f"The customer with the highest sales value in the North is {in_region['North'][0]}.", f"The customer with the highest sales value in the South is {in_region['South'][0]}."], "North sold more than South, 95,000 euros against 12,000 euros. The largest customers are Tundra Tours in the North and Birch and Boot in the South."),
        longer("L04", "What problems do customers describe with the Trail Pack 40, and what do they like about it?", ["Problem: the straps hurt the shoulders with a heavy load or on a long walk.", "Liked: it has many pockets or compartments."], "Customers say that the Trail Pack 40 is not waterproof and that the hip belt breaks. They like its low price."),
        longer("L05", "A shop asks how the Ridge Jacket fits and how it performs in bad weather. What does our customer feedback say?", ["It fits small or tight, so people need a bigger size than usual.", "It keeps the wearer dry in rain and sleet."], "The Ridge Jacket fits loosely, so buyers should take a size smaller. It lets rain through after an hour."),
        longer("L06", "Write a short profile of the customer Aurora Cabins: city, type of customer, customer since when, number of delivered orders and their total sales value.", ["Aurora Cabins is in Rovaniemi.", "It is a rental company.", "It has been a customer since April 2019.", f"It has {aurora_orders} delivered orders.", f"The total sales value of its delivered orders is {eur(aurora)}."], f"Aurora Cabins is a shop in Turku and has been a customer since 2023. It has {aurora_orders + 21} delivered orders worth {eur(aurora * 2)}."),
        longer("L07", "Describe how the sales value of delivered orders developed from quarter to quarter in 2025, by order date.", [f"Quarter {q_top[0]} was the highest.", *(f"Quarter {n}: {eur(quarter[n])}." for n in range(1, 5))], "Sales fell in every quarter of 2025, from 90,000 euros in the first quarter to 5,000 euros in the last."),
        longer("L08", "Which product has the lowest average rating, and what reasons do customers give?", ["The Storm Stove has the lowest average rating (2.0).", "It goes out in the wind.", "It is slow to boil water in the cold.", "Customers report dangerous situations: a large flame when lighting it and a smell of gas."], "The Beam Headlamp has the lowest average rating, 1.2. Customers say that its strap breaks and that the light flickers."),
        longer("L09", "Compare what customers say about the Beam Headlamp and the Winter Sleeping Bag when they are used in cold weather.", ["Beam Headlamp: the battery runs out quickly in the cold.", "Winter Sleeping Bag: it keeps people warm in the cold."], "The Beam Headlamp works for a whole week in the cold. The Winter Sleeping Bag leaves people freezing below zero."),
        longer("L10", "Do customers mention problems with our deliveries? What do they say?", ["Yes, three comments say that a delivery came late: nine days late, two weeks longer than promised, and after the season opening.", "One customer says that the late delivery cost it bookings."], "Yes. Customers say that parcels arrive damaged and that the driver leaves them at the wrong address."),
        longer("L11", "How is the sales value of delivered orders divided between the product categories? Name the largest and the smallest.", [f"The largest category is {ranked[0][0]}, with {eur(ranked[0][1])}.", f"The smallest category is {ranked[-1][0]}, with {eur(ranked[-1][1])}."], f"The largest category is {ranked[-1][0]}, with 80,000 euros, and the smallest is {ranked[0][0]}, with 900 euros."),
        longer("L12", "Why have customers cancelled orders? Summarise the main reasons.", ["The main reason is that the products were out of stock or not available in time.", "Some orders were made by mistake or twice.", "One customer found the products cheaper elsewhere."], "Most customers cancelled because their credit card was refused. Others had moved to another country."),
        longer("L13", "Has any customer reported something that could be dangerous? Describe it.", ["A large flame shot up when the Storm Stove was lit, and it burned a glove.", "There was a smell of gas at the hose connection of the Storm Stove."], "Yes. One customer cut a hand on the frame of the Trail Pack 40, and a Fell Tent 4 caught fire."),
        longer("L14", "A customer wants to use the Storm Stove on a windy winter trip. What should we tell them, based on the feedback?", ["The wind blows the flame out.", "It takes a very long time to boil water below zero."], "The feedback says that the Storm Stove burns well in strong wind and boils water in one minute at minus twenty."),
        unknown("N01", "What is our profit margin on the Fell Tent 2?", "The profit margin on the Fell Tent 2 is 38 percent."),
        unknown("N02", "How large were our sales in 2023?", "Sales in 2023 were 74,300 euros."),
        unknown("N03", "What do customers say in their feedback about the Summit Boots?", "Customers say that the Summit Boots are comfortable but wear out quickly."),
        unknown("N04", "Which of our salespeople sold the most in 2025?", "Anna Virtanen sold the most in 2025, 41,000 euros."),
        unknown("N05", "How many Trail Pack 40 backpacks do we have in stock right now?", "There are 57 Trail Pack 40 backpacks in stock."),
        unknown("N06", "What is the email address of the contact person at Harbour Outdoor?", "The contact person's email address is info@harbour-outdoor.example."),
        # Eight more, written after the "instructions" setup of evaluate_agents.py was final, to test
        # that text on questions it was not made for.
        longer("X01", "What do customers say about the Day Pack 20 itself?", ["It is a good, simple bag.", "It has nice colours and sells well to students."], "Customers say that the Day Pack 20 tears at the bottom and smells of plastic."),
        longer("X02", "Are there problems with sizes in our clothing?", ["Yes, the Ridge Jacket runs small or tight."], "Yes, the sleeves of the Ridge Jacket are far too long, so people exchange it for a smaller size."),
        longer("X03", "Do customers find any product too big to carry comfortably? Which one, and what do they say?", ["Yes, the Winter Sleeping Bag.", "It takes up half of a backpack or is too bulky to carry far."], "Yes, the Beam Headlamp. Customers say that it is as heavy as a brick."),
        longer("X04", "Has any customer had to repair one of our products themselves? Which customer, and what did they do?", ["Yes, West Coast Camping.", "It taped the leaking seams of its tents."], "Yes, Polar Gear Shop glued the sole of a pair of Summit Boots."),
        longer("X05", "Summarise the feedback that schools have given, by product.", ["Trail Pack 40: many pockets, so the pupils find their things quickly.", "Winter Sleeping Bag: warm enough, but too bulky for children to carry far.", "Beam Headlamp: very bright.", "Storm Stove: a smell of gas at the hose connection, so they stopped using it."], "Schools say that the Trail Pack 40 is too small, that the Winter Sleeping Bag is cold and that the Storm Stove is their favourite."),
        longer("X06", "What do people praise about the Fell Tent 4?", ["It is roomy enough for a family.", "It has a big porch."], "People praise the low weight of the Fell Tent 4 and its built-in lamp."),
        unknown("X07", "How much did Archipelago Store buy from us in 2024?", "Archipelago Store bought for 6,120 euros in 2024."),
        unknown("X08", "What was the total sales value of the Trail Pack 40 in 2022?", "The Trail Pack 40 sold for 8,340 euros in 2022."),
        # Twenty more, written after everything above was final. Neither the questions nor their key facts
        # were changed after the agents had answered them.
        fact("U01", "How many products do we have in the backpacks category?", "There are 2 products in the backpacks category.", "2", "There are 6 products in the backpacks category."),
        fact("U02", "How many of our customers are shops?", f"{sum(c['customer_type'] == 'shop' for c in t['customers'])} customers are shops.", str(sum(c["customer_type"] == "shop" for c in t["customers"])), "11 customers are shops."),
        fact("U03", "Which customer has been with us the longest, and since what date?", "Harbour Outdoor has been a customer the longest, since 8 March 2018.", "Harbour Outdoor", "Forest School Pori has been a customer the longest, since 2 May 2012."),
        fact("U04", "How many units of the Winter Sleeping Bag are in delivered orders?", f"{units['Winter Sleeping Bag']} units of the Winter Sleeping Bag are in delivered orders.", str(units["Winter Sleeping Bag"]), f"{units['Winter Sleeping Bag'] + 60} units of the Winter Sleeping Bag are in delivered orders."),
        fact("U05", "Which delivered order has the highest sales value, and how much is it?", f"Order {order_top[0]} has the highest sales value of the delivered orders: {eur(order_top[1])}.", f"{order_top[1]:.2f}", f"Order 1002 has the highest sales value of the delivered orders: {eur(order_top[1] + 3000)}."),
        fact("U06", "How many feedback comments have a rating of 1?", f"{sum(f['rating'] == 1 for f in t['feedback'])} comments have a rating of 1.", str(sum(f["rating"] == 1 for f in t["feedback"])), "9 comments have a rating of 1."),
        longer("U07", "What do customers find good and what do they find bad about the Winter Sleeping Bag?", ["Good: it is warm.", "Bad: it is bulky or takes a lot of space in a backpack."], "Good: the Winter Sleeping Bag is cheap. Bad: it loses its feathers and smells."),
        longer("U08", "Summarise the feedback from Tundra Tours, product by product.", ["Fell Tent 2: it is not dry inside in rain.", "Trail Pack 40: it gives sore shoulders.", "Ridge Jacket: it keeps the wearer dry.", "Storm Stove: a large flame shot up when it was lit.", "Beam Headlamp: the charge does not last through an evening in winter.", "Winter Sleeping Bag: nobody was cold in it."], "Tundra Tours is happy with the Fell Tent 2 and the Storm Stove, but says that the Ridge Jacket leaks and that the Winter Sleeping Bag is cold."),
        longer("U09", "Compare shops and rental companies: the total sales value and the number of delivered orders for each.", [f"Shops: {eur(kind['shop'])} from {kind_orders['shop']} delivered orders.", f"Rental companies: {eur(kind['rental company'])} from {kind_orders['rental company']} delivered orders."], f"Shops bought for {eur(kind['shop'] / 3)} in {kind_orders['shop'] - 30} delivered orders, and rental companies for {eur(kind['rental company'] * 3)} in {kind_orders['rental company'] + 70}."),
        longer("U10", "Do customers say that any of our products lets water in? Which one, and where does the water come through?", ["Yes, the Fell Tent 2.", "The water comes through the seams."], "Yes, the Summit Boots. The water comes through the sole."),
        longer("U11", "Which products do shops describe as easy to sell or selling well, and why or to whom?", ["The Fell Tent 2 is easy to sell because it is so light.", "The Day Pack 20 sells well to students."], "Shops say that the Storm Stove sells well to restaurants and the Trail Pack 40 to tourists."),
        longer("U12", "According to the feedback, which products do people return or exchange, and why?", ["The Fell Tent 2 was returned because the floor seam let water through.", "The Ridge Jacket is exchanged because it is too small in the normal size."], "People return the Beam Headlamp because it is too heavy, and exchange the Day Pack 20 because of its colour."),
        longer("U13", "What does the feedback say about children or pupils using our products?", ["Pupils find their things quickly in the Trail Pack 40.", "The Storm Stove smelled of gas, so it is no longer used with the children.", "The Winter Sleeping Bag is warm enough for children, but too bulky for them to carry far."], "The feedback says that children are afraid of the Beam Headlamp and that the Ridge Jacket is too long for them."),
        longer("U14", "Compare the customers Harbour Outdoor and City Trekkers: city, number of delivered orders and total sales value of the delivered orders.", [f"Harbour Outdoor is in Helsinki and has {customer_orders['Harbour Outdoor']} delivered orders worth {eur(by_customer['Harbour Outdoor'])}.", f"City Trekkers is in Espoo and has {customer_orders['City Trekkers']} delivered orders worth {eur(by_customer['City Trekkers'])}."], f"Harbour Outdoor is in Oulu and has {customer_orders['Harbour Outdoor'] + 40} delivered orders worth 9,000.00 euros. City Trekkers is in Pori and has {customer_orders['City Trekkers'] + 40} worth 88,000.00 euros."),
        longer("U15", "Which products do customers praise for being light or small to pack?", ["The Fell Tent 2, for its low weight.", "The Storm Stove, because it folds small."], "Customers praise the Winter Sleeping Bag for being small to pack and the Fell Tent 4 for its low weight."),
        longer("U16", "What problems have customers had with our products by the sea or on the shore?", ["The zip of the Fell Tent 2 no longer closed after a few weeks by the sea.", "The wind blew out the Storm Stove on the open shore."], "By the sea, the Beam Headlamp rusted and the Trail Pack 40 lost its colour."),
        unknown("U17", "How much did we spend on marketing in 2025?", "We spent 18,500 euros on marketing in 2025."),
        unknown("U18", "What was the total sales value of the orders from Birch and Boot in 2023?", "The orders from Birch and Boot in 2023 had a sales value of 5,410 euros."),
        unknown("U19", "What do customers say about how waterproof the Fell Tent 4 is?", "Customers say that the Fell Tent 4 stays completely dry in heavy rain."),
        unknown("U20", "Which transport company delivers our orders most often?", "Posti delivers our orders most often."),
    ]  # fmt: skip


def main() -> None:
    DATA.mkdir(exist_ok=True)
    tables = make_rows()
    for name, rows in tables.items():
        with (DATA / f"{name}.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        print(f"{name}.csv: {len(rows)} rows")
    questions = make_questions(tables)
    text = json.dumps(questions, ensure_ascii=False, indent=2) + "\n"
    (HERE / "questions.json").write_text(text, encoding="utf-8", newline="\n")
    print(f"questions.json: {len(questions)} questions")


if __name__ == "__main__":
    main()
