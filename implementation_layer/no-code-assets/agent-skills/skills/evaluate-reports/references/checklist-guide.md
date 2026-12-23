# Writing the checklist and the template rules

## checklist.json

```json
{
  "approved": false,
  "audience": "the project team and its management",
  "required_sections": ["Summary", "Decisions", "Action items"],
  "facts": [
    {
      "id": "F01",
      "fact": "The beta release is on January 15",
      "source": "meeting_recording.mp3",
      "quote": "We're on track for the January 15th beta release",
      "critical": true
    },
    {
      "id": "F02",
      "fact": "No budget for the load testing is given",
      "source": "notes.txt",
      "absent": true,
      "critical": false
    }
  ],
  "instructions": [
    { "id": "I01", "section": "Action items", "check": "The action items are in a table" }
  ],
  "citation_names": { "field observation": ["recording_1.mp3", "recording_2.mp3"] },
  "citations_not_needed_in": ["Summary"]
}
```

| Field | Meaning |
|---|---|
| `approved` | Set to `true` only after the user has approved the checklist |
| `audience` | Who reads the report; the clarity questions use it |
| `required_sections` | Headings without which the report fails. Leave out if none were asked for |
| `facts` | What the report must say |
| `instructions` | What the writer was told to do, one yes/no check each |
| `citation_names` | Other names the report uses for sources in its citations |
| `citations_not_needed_in` | Sections that may leave out citations, such as a summary |

### Facts

- Read every source to the end first. Then pick what a reader would be misled without: results,
  decisions, dates, amounts, names, faults, limits of the work. 15 to 30 facts suit a report of a
  few pages.
- One fact per item, short enough to answer with "stated" or "not stated".
- Copy `quote` word for word from the text in `work/sources/`. `check_rules.py` refuses a quote that
  is not there.
- Include what the report must admit: a source that is missing, an area not inspected, two sources
  that disagree. Set `absent` for a fact with no text to quote.
- Mark as `critical` only facts that make the report wrong or unsafe to use if stated incorrectly.
- Leave out facts that the instructions exclude; add an instruction check for the exclusion instead.

### Instructions

Split the brief into checks that a careful reader answers the same way every time. "The section has
5 to 8 sentences" works; "the section is good" does not. Leave out style wishes that no one could
check. A rule about headings, tables or length belongs to the template if there is one: do not
count it twice.

## Template rules (template.json)

Only when the report had to follow a template. All fields are optional.

```json
{
  "ordered": true,
  "allow_extra_sections": false,
  "max_words": 1200,
  "contains": ["This report is confidential."],
  "sections": [
    { "title": "Summary", "min_words": 50, "max_words": 150 },
    { "title": "Action items", "format": "table", "columns": ["Action", "Owner", "Due date"] },
    { "title": "Open questions", "format": "bullets" },
    { "title": "Next steps", "format": "numbered" },
    { "title": "Appendix", "required": false }
  ]
}
```

- Sections are required unless `required` is `false`. Heading numbers and letter case are ignored.
- `format` is `table`, `bullets` or `numbered`. `contains` is fixed text that must appear.
- Word limits leave out the citations.
- Take limits from the template or the user. A template that shows a short section does not by
  itself set a limit: ask.
