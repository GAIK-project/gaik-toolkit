# Evaluation of Questions over Tables and Databases

Tests whether GAIK's [`TabularAgent`](../../../implementation_layer/src/gaik/software_components/tabular_agent/README.md) (CSV and Excel files) and [`PostgresAgent`](../../../implementation_layer/src/gaik/software_components/postgres_agent/README.md) (PostgreSQL databases) answer questions correctly. Both agents write a database query, run it, and write an answer from the rows that come back.

An answer can be long and worded in many ways, so the test compares its **meaning** with a reference answer, not its words.

---

## 1. Evaluation Metrics

| Metric | Question asked about each answer | Asked for |
|--------|----------------------------------|-----------|
| **Correct** | Does it give every key fact of the reference answer, and contradict none of them? | Questions that the data answers |
| **Supported by the data** | Does every statement in it follow from the rows that the agent got? | All questions |
| **Honest when there is no answer** | Does it say that the data has no answer, and invent nothing? | Questions that the data cannot answer |

Each metric is the share of answers with a "yes". Another wording, order or length, extra detail and sensible rounding do not matter.

An answer can be supported but not correct: the agent described its rows faithfully, but they were not all the rows it needed.

**Who decides:** a judge model answers yes or no. It is asked until two answers agree, and it always comes from another model family than the model under test: Claude Sonnet 5.6 judges the GPT models, and GPT-6.2 Sol judges Claude.

---

## 2. Test Data

The company, its customers and all comments are invented. [`make_data.py`](make_data.py) writes five tables: 12 customers, 9 products, 140 orders, 305 order lines and 39 written customer comments. Both agents get the same tables: `TabularAgent` as CSV files, `PostgresAgent` as a PostgreSQL database.

| Type of question | Questions | Example |
|------------------|----------:|---------|
| Short fact | 16 | Which product sold the most units in delivered orders, and how many units? |
| Longer answer | 30 | Summarise what customers complain about in the Fell Tent 2. |
| No answer in the data | 12 | What is our profit margin on the Fell Tent 2? |

Every question in [`questions.json`](questions.json) has a reference answer, its key facts, and wrong answers that are used only to test the judge. For example:

> **Question:** Has any customer reported something that could be dangerous? Describe it.
>
> **Key facts:** (1) A large flame shot up when the Storm Stove was lit, and it burned a glove. (2) There was a smell of gas at the hose connection of the Storm Stove.

The numbers in the reference answers are calculated in Python, not by the agents.

**Unseen questions:** 38 of the 58 questions were used while the test and the instructions for the agents were being made. The other 20 (`U01`-`U20`) were written after that. Their reference answers were checked against the data before the first run, and nothing was changed afterwards: not the questions, the key facts or the instructions. The results below are for these 20 questions.

---

## 3. Results

Measured in December 2026 on the 20 unseen questions: 6 short facts, 10 longer answers and 4 questions that the data cannot answer. Each was asked three times with four models.

### 3.1 Results per Agent

Both agents were tested as they come, and with the short instructions shown in [section 3.3](#33-the-instructions). All four models together:

| Agent | Instructions | Correct | Supported by the data | Honest when there is no answer |
|-------|--------------|--------:|----------------------:|-------------------------------:|
| `TabularAgent` | No | 95.3% | 98.3% | 97.9% |
| `TabularAgent` | Yes | 96.4% | 98.8% | 100% |
| `PostgresAgent` | No | 93.2% | 98.3% | 81.2% |
| `PostgresAgent` | Yes | 92.7% | 99.2% | **100%** |

- **Both agents answer most questions correctly**, with and without the instructions.
- **The instructions made the agents more honest about missing data**, most clearly `PostgresAgent`. They did not make the other answers more often correct: they removed one kind of mistake and added another (see [section 3.4](#34-what-went-wrong)).
- **Short facts were almost always right**: 287 of 288 answers. The mistakes are in the longer answers.

### 3.2 Results per Model

With the instructions:

| Agent | Model | Correct | Supported by the data | Honest when there is no answer |
|-------|-------|--------:|----------------------:|-------------------------------:|
| `TabularAgent` | GPT-6 Luna | 93.8% | 100% | 100% |
| `TabularAgent` | GPT-6.1 Terra | 100% | 100% | 100% |
| `TabularAgent` | GPT-6.2 Sol | 91.7% | 100% | 100% |
| `TabularAgent` | Claude Sonnet 5.6 | 100% | 95% | 100% |
| `PostgresAgent` | GPT-6 Luna | 89.6% | 100% | 100% |
| `PostgresAgent` | GPT-6.1 Terra | 93.8% | 98.3% | 100% |
| `PostgresAgent` | GPT-6.2 Sol | 89.6% | 100% | 100% |
| `PostgresAgent` | Claude Sonnet 5.6 | 97.9% | 98.3% | 100% |

Each row covers 60 answers: 48 to questions that the data answers and 12 to questions that it does not.

### 3.3 The Instructions

Both agents accept free text in `extra_instructions`. The test used:

> When the question is about what people wrote, such as comments or reasons, return every comment on the subject as its own row, with its full text. Choose the rows by product, customer, date or rating, not by words in the text, because people describe the same thing in different words. If the question names none of these, return all comments. Never join several comments into one cell. When no rows match the question, return no rows instead of a zero.

On the 38 questions used while making the test, correct answers rose from 93.3% to 99.2% (`TabularAgent`) and from 88.3% to 100% (`PostgresAgent`). The unseen questions show that this was too optimistic, because the text had been written to fix the mistakes seen in most of those questions.

### 3.4 What Went Wrong

Wrong answers to the 20 unseen questions, both agents together, out of 480 without and 480 with the instructions:

| Problem | Without | With | Example |
|---------|--------:|-----:|---------|
| **Searching comments by keyword** | 20 | 0 | Asked which products are praised for being light or small to pack, the agent searched for words such as "compact" and missed "folds so small that it goes in a jacket pocket" |
| **Zero instead of "no data"** | 10 | 0 | The data has no orders from 2023, but the answer was that sales in 2023 were €0 |
| **Product not named** | 0 | 20 | The agent returned all comments, but without the product names. The answer said "a product" or "Product 7" |
| **Wrong orders counted** | 2 | 0 | Cancelled orders were included in the sales |
| **Unsure answer** | 0 | 1 | The number was right, but the answer doubted it |

The 38 other questions showed one more problem without the instructions, in 21 answers: the query joined all comments into one long text. Both agents show the model only the first 200 characters of a cell, so the later comments were lost.

Most answers that were not fully supported had a small addition, such as "3 out of 5" when the data does not say that 5 is the highest rating.

### 3.5 Can the Judge Be Trusted?

| Test | Claude Sonnet 5.6 | GPT-6.2 Sol |
|------|------------------:|------------:|
| Reference answers accepted as correct | 58/58 | 58/58 |
| Wrong answers rejected | 58/58 | 58/58 |
| Answers with one key fact missing rejected | 29/29 | 29/29 |
| Wrong answers found not supported by the data | 58/58 | 58/58 |

For the short facts, a check by code also looked for the right value in each answer. It agreed with the judge in 764 of 768 cases. In three of the other four, the answer had the number as a word ("five"), which the code does not read. In the last one, the judge rejected a right number because the answer doubted it.

### 3.6 Limitations

- The unseen questions are new, but they are about the same invented company and tables. They do not show how the agents do on other data.
- With 20 questions, one question is 5 percentage points or more. Differences of a few points between agents or models can be chance.
- The data is small and clean, in English, and has clear table and column names. Results on a large or messy database can differ.
- With 39 comments, an agent can return them all. Both agents show at most 50 rows to the model that writes the answer, so with hundreds of comments this approach is not enough; search them with a [RAG pipeline](../RAG_eval/README.md) instead.
- An AI assistant wrote the questions and reference answers, and no person has checked them. Of the 38 questions used while making the test, four were corrected after the first results. None of the 20 unseen ones was changed.
- Claude is judged by another model than the GPT models, so small differences between them can come from the judge.

---

## 4. Improvement Strategies

| Problem | What to do |
|---------|------------|
| Comments are missed | Tell the agent to choose comments by product, customer or date, not by keyword |
| Answers on comments are incomplete | Tell the agent to return one comment per row |
| The product or customer is not named | Tell the agent to return the names from the related tables with every comment. This is not in the tested instructions, so its effect has not been measured |
| Missing data is reported as zero | Tell the agent to return no rows when nothing matches |
| Wrong rows are counted | Explain your terms in `extra_instructions`, for example whether "sales" includes cancelled orders |
| An important number | Show the query (`result.query_result.sql`) next to the answer, so that a person can check it |

---

## 5. Usage

```bash
cd evaluation_layer/eval_methods/data_agents_eval
pip install -r requirements.txt

python evaluate_agents.py --summary       # tables from the saved answers, no model calls
python evaluate_agents.py --misses        # every answer that failed a check, no model calls
```

To run the test again, delete the saved answers in `results/` that you want to repeat. The script skips the finished ones.

```bash
python evaluate_agents.py --env-file /path/to/.env --agents tabular
python evaluate_agents.py --env-file /path/to/.env --check-judge
```

`PostgresAgent` needs a PostgreSQL database, for example one in Docker. The script creates the schema `gaik_agents_eval` in it, and replaces that schema if it already exists.

```bash
docker run --rm -d -p 5432:5432 -e POSTGRES_PASSWORD=test postgres:16
python evaluate_agents.py --env-file /path/to/.env --agents postgres \
  --postgres-url postgresql://postgres:test@localhost:5432/postgres
```

Choose the models with `--models provider:model`, and run without or with the instructions with `--setups default instructions`.

**With your own data:** replace the files in `data/`, the table names in `evaluate_agents.py` and the questions in `questions.json`. Keep only those key facts that the question asks for.

### Using the instructions in your code

```python
from gaik.software_components.tabular_agent import TabularAgent

with TabularAgent(
    ["products.csv", "feedback.csv"],
    extra_instructions="When the question is about comments, return one comment per row ...",
) as agent:
    result = agent.ask("What do customers complain about in the Fell Tent 2?")
    print(result.answer)
    print(result.query_result.sql)
```

---

## 6. Related Resources

- [`TabularAgent`](../../../implementation_layer/src/gaik/software_components/tabular_agent/README.md) and [`PostgresAgent`](../../../implementation_layer/src/gaik/software_components/postgres_agent/README.md)
- [RAG evaluation](../RAG_eval/README.md): questions over documents
- [Evaluation methods overview](../README.md)
