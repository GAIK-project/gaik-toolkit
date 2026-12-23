# Evaluation of Document Classification

Tests whether GAIK's [`DocumentClassifier`](../../../implementation_layer/src/gaik/software_components/doc_classifier/README.md) recognises the type of a document, such as an invoice or a contract, and says "unknown" when none of the given types fits.

The classifier gets a file and a list of type names. It reads the first 1,000 characters of a PDF or Word file, or the whole picture of a scan, and a language model chooses one of the names or "unknown".

---

## 1. Evaluation Metrics

| Metric | Meaning |
|--------|---------|
| **Accuracy** | The share of all documents that got the right answer |
| **Correctly "unknown"** | The share of documents that fit no type and were answered with "unknown" |
| **Precision** (per type) | Of the documents called an invoice, how many are invoices? |
| **Recall** (per type) | Of the real invoices, how many were called an invoice? |
| **F1** (per type) | Precision and recall combined into one number from 0 to 1 |

Plain code compares each answer with the correct type. No judge model is needed.

A failed model call makes the classifier answer "unknown", which would look like a real answer. The script therefore asks again, and counts the failed calls separately. There were none in this test.

---

## 2. Test Data

100 invented documents, one page each: 10 of each type below, and 20 that fit none of them, such as a recipe, a timetable or a quotation.

| Type | What makes a document this type |
|------|---------------------------------|
| Invoice | Asks the reader to pay for goods or services |
| Receipt | Confirms that a payment has been received |
| Purchase order | A buyer orders goods or services from a supplier |
| Contract | Two or more parties agree on rights and duties that bind them |
| Report | Presents the findings or results of work, a study or a period |
| Meeting minutes | Records who met, what was discussed and what was decided |
| CV | Describes one person's work experience, education and skills |
| Policy | Sets rules that the people of an organisation must follow |

The classifier gets only the names, not these descriptions.

- **Files:** 47 PDFs, 27 Word files and 26 scans (tilted, noisy and slightly blurred pictures)
- **Languages:** 69 in English and 31 in Finnish. The type names are always in English
- **Difficulty:** 67 are ordinary documents and 33 were made hard on purpose:

| Kind of hard document | Documents | Example |
|-----------------------|----------:|---------|
| Looks like another type | 14 | An order confirmation, which is not a purchase order |
| Words that mislead | 11 | A board game with invoice cards and receipt cards |
| Type becomes clear late | 8 | A garden newsletter that ends with an invoice |

Each text was written separately, without a common template. The files and their correct answers were locked before the first run: [`answers.json`](answers.json) holds a fingerprint of every file, and the test stops if a file has changed. Nothing was changed after the results were seen.

---

## 3. Results

Measured in December 2026. Four models classified every document three times: 1,200 answers.

### 3.1 Main Result

| Model | Type visible in the first 1,000 characters (92 documents) | Type visible only later (8 documents) | All 100 documents |
|-------|----------:|----------:|----------:|
| GPT-6 Luna | 99.3% | 0% | 91.3% |
| GPT-6.1 Terra | 100% | 0% | 92% |
| GPT-6.2 Sol | 100% | 0% | 92% |
| Claude Sonnet 5.6 | 100% | 0% | 92% |
| **All four** | **99.8%** | **0%** | **91.8%** |

The numbers are accuracy.

- **What the classifier could read, it classified correctly**: 1,102 of 1,104 answers, including look-alikes, misleading words, scans and Finnish documents.
- **What it could not read, it always got wrong.** The classifier reads only the first 1,000 characters of a PDF or Word file, so no model saw the part that shows the type.
- **The total depends on the mix of documents.** Eight of the 100 were made to show their type late. With more or fewer of them, the total would be lower or higher.
- **The models were equally good.** This test does not show that one is better than another.

### 3.2 Results per Type

All 100 documents and all four models:

| Type | Precision | Recall | F1 |
|------|----------:|-------:|---:|
| Invoice | 1.000 | 0.900 | 0.947 |
| Receipt | 1.000 | 0.900 | 0.947 |
| Purchase order | 0.982 | 0.900 | 0.939 |
| Contract | 1.000 | 0.900 | 0.947 |
| Report | 0.947 | 0.900 | 0.923 |
| Meeting minutes | 1.000 | 0.900 | 0.947 |
| CV | 1.000 | 0.900 | 0.947 |
| Policy | 1.000 | 0.900 | 0.947 |

Recall is 0.900 for every type because each has one document whose type becomes clear late, and that one was always missed.

**Correctly "unknown":** 99.2% (238 of 240 answers).

### 3.3 Reading the Whole First Page

With `parser="vision"`, a model reads the whole first page of a PDF as a picture. The same 47 PDFs, with the same models and three runs each:

| Setting | Accuracy, 47 PDFs | Of these, 4 with a late type |
|---------|---------:|---------:|
| As it comes (first 1,000 characters) | 91.5% | 0% |
| `parser="vision"` (whole first page) | **99.3%** | **93.8%** |

This needs one more model call per document. It does not work for Word files; save those as PDF first.

### 3.4 What Went Wrong

As it comes, 98 of 1,200 answers were wrong:

| Problem | Answers | Example |
|---------|--------:|---------|
| **Type not in the part that was read** | 96 | A newsletter that ends with an invoice was called "unknown" (90 answers) or "report" (6 answers) |
| **Look-alike** | 2 | An order confirmation was called a purchase order (GPT-6 Luna) |

**The confidence score did not warn about these mistakes.** The wrong answers had a confidence of 0.67 to 0.99, and 86 of the 98 had 0.9 or more. The model is sure about the text it got, and does not take into account that there may be more.

With `parser="vision"`, 4 of 564 answers were wrong. Claude Sonnet 5.6 called a founder's letter that ends with a working time policy "unknown" in all three runs, because only its last paragraph is a policy. That answer can be defended. GPT-6 Luna once called a newspaper article a report.

### 3.5 Limitations

- An AI assistant wrote the documents and decided the correct types, and no person has checked them. They are likely to be tidier and more alike than real documents.
- The documents were written by a Claude model, which could give Claude Sonnet 5.6 an advantage. No such advantage is visible in the results.
- Most documents name their type in the title, as many real ones do. Documents without a clear title can be harder.
- The scans are made by a script and are easy to read. Creased paper, photos taken with a phone and handwriting were not tested.
- All documents have one page. Files with several documents in one were not tested.
- The late documents are all in English, and none of them is a scan. Section 3.3 has only four of them.

---

## 4. Improvement Strategies

| Problem | What to do |
|---------|------------|
| The type is not at the start of the document | Use `parser="vision"` for PDFs, and save Word files as PDF first |
| PDFs that are scans | Use `parser="vision"`. The default reads only the text stored in the file, and a scan has none |
| A look-alike is taken for a type | Add it as a type of its own, for example "order confirmation" |
| Many documents are "unknown" | Read a few of them. They may be a type that is missing from your list, or show their type late |
| "unknown" because a call failed | Look for "Classification error" in `reasoning`, and classify the file again |
| Deciding what a person should check | Do not rely on the confidence score alone. Check everything that is "unknown", and a sample of the rest |

---

## 5. Usage

```bash
cd evaluation_layer/eval_methods/classification_eval
pip install -r requirements.txt

python evaluate_classifier.py --summary            # tables from the saved answers, no model calls
python evaluate_classifier.py --misses             # every wrong answer, no model calls
python evaluate_classifier.py --summary --vision   # the same for the test in section 3.3
```

To run the test again, delete the saved answers in `results/` that you want to repeat. The script skips the finished ones.

```bash
python evaluate_classifier.py --env-file /path/to/.env
python evaluate_classifier.py --env-file /path/to/.env --vision
```

The documents are in [`documents/`](documents), and the texts they are made from in [`texts/`](texts). `python make_documents.py --check` checks that every file is complete and unchanged.

**With your own data:** put your files in `documents/`, list them with their correct types in `answers.json`, and change the type names in `types.json`.

### Reading the whole first page in your code

```python
from gaik.software_components.doc_classifier import DocumentClassifier
from gaik.software_components.llm import get_llm_config

classifier = DocumentClassifier(get_llm_config("azure"))
result = classifier.classify("letter.pdf", ["invoice", "contract", "report"], parser="vision")
print(result["letter.pdf"]["class"])
```

---

## 6. Related Resources

- [`DocumentClassifier`](../../../implementation_layer/src/gaik/software_components/doc_classifier/README.md) and its [example](../../../implementation_layer/examples/software_components/classifier/README.md)
- [Parsing evaluation](../parsing_eval/README.md): how well the text of a document is read
- [Extraction evaluation](../extraction_eval/README.md): the usual next step after classification
- [Evaluation methods overview](../README.md)
