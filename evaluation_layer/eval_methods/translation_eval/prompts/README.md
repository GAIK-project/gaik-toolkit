# Prompts

| File | Role |
|---|---|
| [translate.system.txt](translate.system.txt) | System prompt used for translation |
| [translate.user.txt](translate.user.txt) | User message for translation; `{source}` is the Finnish text |
| [mqm-v1.system.txt](mqm-v1.system.txt) | Judge rubric: MQM error categories, severity definitions and acceptable paraphrases |
| [mqm-v1.user.txt](mqm-v1.user.txt) | Judge message; `{source}` and `{candidate}` are the two texts |
| [mqm-v1.schema.json](mqm-v1.schema.json) | The judge's structured answer: errors, adequacy, fluency and summary |

## What the judge receives and returns

Each call gets the rubric, one Finnish source and one English candidate, with no
reference translation, model name or competing translation. The reference
translation is judged the same way as any model's output. Each error comes with a
category, severity, quoted source and target text, explanation and correction.

This **invented example** shows the shape of an answer; it is not a real result:

```text
Finnish source:
Koulutus alkaa maanantaina ja kestää kaksi päivää samassa luokkahuoneessa Helsingissä.

Candidate translation:
The course starts on Monday and lasts five days in the same classroom in Helsinki.
```

```json
{
  "errors": [
    {
      "target_span": "five days",
      "source_span": "kaksi päivää",
      "category": "accuracy/mistranslation",
      "severity": "major",
      "explanation": "The duration changed from two days to five.",
      "correction": "two days"
    }
  ],
  "adequacy": 80,
  "fluency": 100,
  "summary": "The translation is fluent but changes the course duration."
}
```

Critical errors count 10 points, major 5 and minor 1. Here one major error in a
10-word source gives `5 / 10 × 100 = 50` error points per 100 words. The adequacy
and fluency ratings do not affect the score.

The toolkit's
[`LLMJudge`](../../../../guidance_layer/docs/software_components/llm_judge.md)
checks extracted fields with a different rubric, so this evaluation calls the
models directly. See the [evaluation](../README.md) for the results.
