# Parsing Evaluation

Tests whether a document parser keeps the content of a document correct and in the right place, in two ways:

- **On a public benchmark**: GAIK's `MultimodalParser`, Docling and PyMuPDF compared on 40 table documents from ParseBench. See the [results](#4-results-comparing-parsers-with-parsebench).
- **On a company's own documents**: the purchase order process of a manufacturing company, tested against order confirmations that its own specialists verified. See the [results](#5-results-purchase-orders-in-a-real-company).

---

## 1. What Parsing Evaluation Is

A parser turns a PDF or a scanned page into text that software or an AI model can use. Parsing evaluation compares that text with the correct content of the page and asks:

- Is everything there, with nothing added?
- Is every number and word right?
- Is every value still in the right row and column, under the right heading?

The last question is the hardest one. This invented table has a heading that covers two columns:

<table>
  <tr><th rowspan="2">Product</th><th colspan="2">Price (EUR)</th></tr>
  <tr><th>1–99 pcs</th><th>100+ pcs</th></tr>
  <tr><td>Rod 10 mm</td><td>4.20</td><td>3.80</td></tr>
  <tr><td>Rod 12 mm</td><td>5.10</td><td>4.60</td></tr>
</table>

A plain-text parser may return it like this:

```text
Product Price (EUR)
1–99 pcs 100+ pcs
Rod 10 mm 4.20 3.80
Rod 12 mm 5.10 4.60
```

Every character is right, but the text no longer says which price belongs to which quantity. A reader can guess it here. In a wide table with empty cells, or with several tables side by side, a guess can go wrong.

Parsing is usually the first step of a solution, so its errors reach every later step. A quantity read from the wrong column becomes a wrong order line, even if everything after the parser works perfectly.

## 2. Why a Labelled Dataset Is Needed

A labelled dataset is a set of documents where the correct result is already known and checked by a person. Without one, you can only say that the output looks right. With one, you can:

- **Measure** how often the parser is right
- **Compare** parsers and models on the same pages
- **Notice** when a new model or version makes things worse

Two rules keep the labels useful:

1. **Labels come from the document, never from the tool being tested.** A parser checked against its own output always passes.
2. **Labels are checked too.** A wrong label makes a correct result look like an error. The [purchase order test](#5-results-purchase-orders-in-a-real-company) has an example.

## 3. ParseBench

[ParseBench](https://github.com/run-llama/ParseBench) is a public benchmark for document parsers, made by LlamaIndex. Its [dataset](https://huggingface.co/datasets/llamaindex/ParseBench) has about 2,000 pages from real insurance, finance and government documents, checked by people. The code and the dataset are under the Apache 2.0 licence, and the method is described in a [paper](https://arxiv.org/abs/2604.08538).

It tests five abilities separately, because a parser can be good at one and poor at another:

| Ability | What is tested | Pages |
|---------|----------------|------:|
| **Tables** | Values stay in the right row and column, also with merged cells and headings on several levels | 503 |
| **Charts** | Values are read from charts with the right series and label | 568 |
| **Text content** | Nothing is missing, invented or in the wrong order | 506 |
| **Formatting with meaning** | Strikethrough, footnote marks, bold text and headings are kept | 476 |
| **Location on the page** | Each piece of content can be traced to its place on the page | 500 |

The results below use the first version of ParseBench. [ParseBench 2](https://huggingface.co/datasets/llamaindex/ParseBench-2) adds forms and gives serious errors more weight. Scores from the two versions cannot be compared.

## 4. Results: Comparing Parsers with ParseBench

### 4.1 What was compared

| Parser in GAIK | How it works | Tables in its output |
|----------------|--------------|----------------------|
| `MultimodalParser` | A vision language model reads the whole PDF | HTML tables, which can hold merged cells |
| `DoclingParser` | A local layout and table recognition model | Markdown tables, which cannot hold merged cells |
| `PyMuPDFParser` | Reads the text stored in the PDF, without AI | Plain text, no tables |

Docling was tested twice: with the Markdown output that `DoclingParser` returns, and with the same result exported as HTML. The parsers ran in GAIK's own copy of ParseBench on 3 June 2026.

### 4.2 Metrics

All are better when higher.

| Metric | What it measures |
|--------|------------------|
| **Cells in place (GriTS)** | Whether each cell has the right content in the right row and column, from 0 to 1 |
| **Table structure (TEDS)** | How few changes would turn the parsed table into the correct one, from 0 to 1 |
| **Matching rows and columns (TRM)** | The share of rows and columns that match the correct table, from 0 to 1 |
| **Correct values** | How many of 30 requested values a language model finds correctly when it sees only the parser's output |

The first three compare tables directly. The last one tests what matters in practice: whether the next step gets the right value.

### 4.3 Table quality on 40 documents

| Parser | Cells in place (GriTS) | Table structure (TEDS) | Matching rows and columns (TRM) |
|--------|-----------------------:|-----------------------:|--------------------------------:|
| `MultimodalParser`, GPT-5.5 | **0.961** | **0.946** | 0.819 |
| `MultimodalParser`, Gemini 3.5 Flash | 0.952 | 0.924 | **0.865** |
| `MultimodalParser`, GPT-5.4 mini | 0.901 | 0.887 | 0.706 |
| Docling, exported as HTML | 0.890 | 0.812 | 0.622 |
| Docling, Markdown | no HTML table | no HTML table | no HTML table |
| PyMuPDF | no HTML table | no HTML table | no HTML table |

**Why two rows have no score:** these metrics compare HTML tables only. Docling's Markdown and PyMuPDF's plain text contain none, so there is nothing to compare, and ParseBench records 0.000. That zero is about the output format, not about how well the page was read: the same Docling result scores 0.890 as HTML.

### 4.4 Finding values in the parsed text

A language model (GPT-5.4 mini) saw only the parser's output for nine of the 40 pages and was asked for 30 values. The correct values were taken from the checked tables of the dataset. This test ran on 9 June 2026.

| Parser | All values | Easy and medium pages (5) | Hard pages (4) |
|--------|-----------:|--------------------------:|---------------:|
| `MultimodalParser`, GPT-5.5 | **30/30** | 17/17 | **13/13** |
| `MultimodalParser`, Gemini 3.5 Flash | **30/30** | 17/17 | **13/13** |
| Docling, exported as HTML | 29/30 | 17/17 | 12/13 |
| Docling, Markdown | 28/30 | 17/17 | 11/13 |
| PyMuPDF | 28/30 | 17/17 | 11/13 |
| `MultimodalParser`, GPT-5.4 mini | 27/30 | 17/17 | 10/13 |

### 4.5 What the results show

- **`MultimodalParser` kept table structure best**, with all three models. Docling came close on average, but lost the structure of single pages: on one it scored 0.067 for cells in place, where `MultimodalParser` scored 1.000.
- **On easy and medium pages every parser was good enough.** All 17 values were found from every output.
- **Hard pages made the difference.** On a page with three price tables side by side, plain text mixed the tables, and one price was read from the wrong place.
- **A vision model is not automatically better.** With the smallest model, `MultimodalParser` misread merged cells on one page and found fewer values than PyMuPDF.
- **A stronger model can make up for a weaker parser.** When GPT-5.5 or Gemini 3 Flash looked for the values, they found all 30 in PyMuPDF's plain text too.

### 4.6 Which parser to start with

| Your documents | Start with |
|----------------|------------|
| Digital PDFs with running text or simple tables | `PyMuPDFParser` |
| Tables with a clear layout, processed locally without a model provider | `DoclingParser` |
| Merged cells, headings on several levels or several tables side by side | `MultimodalParser` with a strong model |

Then test the choice on your own documents, as in the next section.

## 5. Results: Purchase Orders in a Real Company

ParseBench shows how parsers compare in general. It does not show whether a solution works on your documents. This example applies the same idea, documents with known correct answers and automatic checks, to one company's own purchase orders. It does not use ParseBench's documents or scores.

A manufacturing company receives purchase orders as PDFs from several customers, each with its own layout. Its solution, built with GAIK, reads each order, finds the matching prices and prepares an order confirmation. The orders are confidential, so this page describes the method and the results only.

Two questions were tested:

1. Does the solution get the order lines right?
2. If it makes an error, can a second AI model find it before a person approves the order?

### 5.1 Order lines compared with verified confirmations

**Labelled data:** 18 real purchase orders from two customers, each with the order confirmation that the company's specialists had made and verified. Three orders were left out of the score before counting: two had known problems in the source data, and one had an accepted difference. That left 15 orders with 74 order lines.

**Method:** the solution processed each order from start to finish. A script compared every line with the verified confirmation. A line counts as correct when all of these match:

| Checked | Rule |
|---------|------|
| **Line number** | The same line, ignoring zeros at the start |
| **Quantity** | The same amount, allowing for different units, such as kilograms and tonnes |
| **Product type** | The same type; 27 lines had no type in the verified data, so any type was accepted |

Prices and margins were not checked.

**Result (May 2026, one run):**

| Measure | Result |
|---------|-------:|
| Correct order lines | **71/74 (96%)** |
| Orders with every line correct | **12/15** |
| Orders with the right number of lines | **15/15** |

The three lines that did not match:

| Line | What happened |
|------|---------------|
| 1 | The confirmation had the quantity rounded; the solution kept the decimals |
| 2 | The verified data itself had the wrong quantity, found later by reading the order again |
| 3 | Quantity and product type both differed; the expected quantity is not printed on the order |

This is why every miss should be read by a person: only one of the three may be a real reading error.

### 5.2 Finding errors with a judge model

**Labelled data:** eight cases made from five purchase orders. Each case has the order and one extraction result, where a person marked every checked field as right or wrong. Together they hold 8 errors and 64 correct fields. Six cases contain errors, such as a shortened quantity, missing order lines, or a value lost at a page break. Two have none, to show whether the judge raises false alarms. One error was planted, and the others follow errors seen in the real solution.

**Method:** a judge model sees the page images and the extracted values, and marks the fields that look wrong. Eight models were compared in April 2026.

| Judge model | Errors found | False alarms |
|-------------|-------------:|-------------:|
| Gemini 3 Flash | **8/8** | **0** |
| Claude Opus 4.7 | **8/8** | 6 |
| GPT-5.5 | **8/8** | 8 |
| GPT-5.4 | **8/8** | 8 |
| GPT-5.4 mini | **8/8** | 8 |
| Gemini 3.1 Flash Lite | **8/8** | 8 |
| Claude Haiku 4.5 | 7/8 | 21 |
| Claude Sonnet 4.6 | 6/8 | 6 |

- **Six of the eight models found every error.** The difference is in false alarms, which decide how much checking is left for people.
- **Settings matter as much as the model.** With reasoning set to low, Gemini 3 Flash found 7 of the 8 errors and raised 2 false alarms.
- **A judge supports the person who approves the order; it does not replace them.** Eight cases are too few to rely on it alone.

## 6. Common Parsing Errors

| Error | What it causes | What helps |
|-------|----------------|------------|
| **Lost columns**: values stay, but their columns are gone | A value is read under the wrong heading | A parser that outputs HTML tables |
| **Merged cells misread** | A heading is linked to the wrong values | `MultimodalParser` with a stronger model |
| **Tables side by side mixed together** | Values from different tables end up in one row | A parser that recognises layout |
| **Content lost at a page break** | A line or part of it is missing | Compare the number of lines with the document |
| **Missing rows in long tables** | The result looks complete but is not | Count the rows; test with your longest document |
| **Number format misread**, such as `3.000` meaning three thousand | The quantity is wrong by a factor of a thousand | State the number format in the instructions; check that quantity × price = total |

## 7. Evaluate Parsing on Your Own Documents

1. **Collect 10 to 20 documents**, both ordinary and difficult: long tables, merged cells, scans, and every layout you receive.
2. **Write down the correct answers from the documents.** Let someone who knows the documents check them. Include the values that matter most, such as quantities and line numbers.
3. **Decide the matching rules before you run the test**, for example whether `3,000` and `3000` are the same.
4. **Run each parser on the same documents** and compare the results with the answers in code.
5. **Test the next step too.** Check whether the values taken from the parsed text are right, as in [section 4.4](#44-finding-values-in-the-parsed-text).
6. **Read every miss.** Is it the parser, the next step, or the answer itself?
7. **Repeat the test** when you change the parser, the model or the instructions.

The parsers in GAIK can be tried on the same file:

```python
from gaik.software_components.parsers import DoclingParser, PyMuPDFParser

plain_text = PyMuPDFParser().parse_document("order.pdf")["text_content"]
markdown = DoclingParser().parse_document("order.pdf")["text_content"]
```

For `MultimodalParser`, see the [parsers README](../../../implementation_layer/src/gaik/software_components/parsers/README.md).

To run ParseBench itself (needs an API key for the parser you test):

```bash
pip install "parse-bench[runners]"
parse-bench pipelines                                   # the parsers you can choose from
parse-bench run <pipeline_name> --test                  # a quick try with a few files
parse-bench run <pipeline_name> --group table           # the table pages only
```

To test a parser that is not in the list, add it as described in ParseBench's [guide](https://github.com/run-llama/ParseBench/blob/main/docs/extending.md).

## 8. Limits of These Results

- **The samples are small.** The table test used the first 40 of 284 documents, not a random selection. In the value test, one value is 3 percentage points.
- **Each test ran once.** AI models give slightly different results each time, so small differences, such as 0.961 and 0.952, mean nothing.
- **The models are from the first half of 2026.** Newer models can give other results.
- **The first 40 table documents say nothing about** scanned pages, handwriting, charts or Finnish documents.
- **The purchase order results apply to one company** and to the layouts of its customers.
- **The parser runs and the purchase orders are not in this repository.** The orders are confidential. The table documents are public in the ParseBench dataset.

## 9. Related Resources

- **Website page**: [Parsing Evaluation](https://gaik-project.github.io/gaik-toolkit/evaluation-layer/parsing-eval/)
- **Parsers in GAIK**: [parsers README](../../../implementation_layer/src/gaik/software_components/parsers/README.md)
- **Extraction Evaluation**: [../extraction_eval/README.md](../extraction_eval/README.md)
- **ParseBench**: [code](https://github.com/run-llama/ParseBench), [dataset](https://huggingface.co/datasets/llamaindex/ParseBench), [paper](https://arxiv.org/abs/2604.08538)
- **Article**: [How to Accurately Extract Everything from Documents Using AI](https://medium.com/ai-advances/how-to-accurately-extract-everything-from-documents-using-ai-cf12d0125238?sk=a2a6db49c124da35bdd06addd0af6fde)
