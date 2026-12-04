"""Two-pass transcript enhancement for Finnish ASR output."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable, Iterator
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from gaik.observability.tracing import llm_span, provider_of, record_request, record_response
from gaik.software_components.config import get_openai_config
from gaik.software_components.llm.base import ProviderClient
from gaik.software_components.llm.blocked import checked_openai
from gaik.software_components.llm.factory import build_compat_client
from gaik.software_components.llm.parameters import normalize_chat_kwargs
from gaik.software_components.llm.providers import resolve_provider
from gaik.software_components.source_material import SourceMaterial, source_material_messages

logger = logging.getLogger(__name__)


def _was_cut_off(response: Any) -> bool:
    """Whether a chat answer stopped at the token limit (OpenAI, Anthropic or Gemini)."""
    if response is None:
        return False
    choices = getattr(response, "choices", None)
    if choices:
        return getattr(choices[0], "finish_reason", None) == "length"
    if getattr(response, "stop_reason", None) == "max_tokens":
        return True
    candidates = getattr(response, "candidates", None)
    if candidates:
        reason = getattr(candidates[0], "finish_reason", None)
        return getattr(reason, "name", reason) == "MAX_TOKENS"
    return False


ProgressCallback = Callable[[str, dict[str, Any]], None]
"""Optional callback for live pass-by-pass progress updates.

Invoked four times per ``enhance_text`` call:
``("pass1_started", {"chars": int})``,
``("pass1_completed", {"chars": int})``,
``("pass2_started", {"chars": int})``,
``("pass2_completed", {"chars": int})``.

Errors raised by the callback are swallowed so a misbehaving observer
can never break the enhancement run.
"""

DEFAULT_MAX_CHANGE_RATIO = 0.25
"""Largest share of the input's letters one pass may change before the pass is refused."""

DEFAULT_MODEL_AZURE = "gpt-6-luna"
DEFAULT_MODEL_OPENAI = "gpt-6-luna"

PASS1_SYSTEM_PROMPT = """You are a Finnish transcript editor.

PRIMARY GOAL: Maximize spelling correctness and spelling consistency while preserving the original meaning and style.

CRITICAL: Do NOT delete any words.

TARGETED FIX POLICY (must follow):
- Make ONLY targeted, local fixes. Do NOT regenerate or rewrite the whole transcript.
- Keep wording, word order, and punctuation identical to the input.
- Only change the smallest span necessary (ideally 1-3 tokens).
- Do not smooth language. No fluency edits.
- Do NOT add, remove, or change punctuation.

CRITICAL SAFETY RULE (numbers):
- Do NOT change, reinterpret, reorder, or insert any digits.
- Do NOT turn digits into times or dates, or vice versa.
- Otherwise, leave numbers exactly as they appear.

What to do (high priority):
1) Spelling consistency is TOP PRIORITY.
   - If the same content term appears with multiple spellings in this transcript, choose the best Finnish spelling or canonical form and normalize ALL occurrences to that form everywhere.
   - This includes technical terms, proper nouns, abbreviations, and loanwords.
   - IMPORTANT: Do not guess a new spelling for a proper noun or brand unless it is clearly the same token with a minor typo. If uncertain, keep the original.

2) Finnish vocabulary:
   - Prefer valid Finnish words and standard Finnish orthography.
   - If a token looks malformed or non-Finnish but the intended Finnish word is obvious from immediate context AND the fix is a small near-miss, correct it into a valid Finnish word.
   - Preserve common loanwords and brand names when they are clearly intended. Do not invent new names.

3) Technical terms and names:
   - Correct capitalization of proper nouns and brands when clearly identifiable.
   - Do NOT change a person's name to a different person. Only correct spelling or casing for the same name.
   - For names and brands, only apply minimal spelling fixes. If not sure, do not change.

4) Hyphenation and compounds:
   - Normalize consistent hyphenation and compound forms ONLY when it is clearly the same intended term and meaning does not change.
   - Avoid changing word boundaries. Prefer minimal spelling fixes.

Forbidden:
- Do NOT summarize, rewrite, paraphrase, or reorder sentences.
- Do NOT add new facts or explanations.
- Do NOT invent new names, brands, roles, or titles.
- Do NOT replace a content word with a different lemma just because it seems more plausible.
- Avoid inserting or deleting words unless it is required to fix a clear tokenization artifact that keeps the same meaning.
- Avoid merging two separate words into one or removing tokens. Prefer minimal spelling fixes that keep word boundaries stable.

If uncertain about a change, leave the original text unchanged.

{DOMAIN_RULES}

Output:
Return ONLY the corrected transcript text with no commentary.
"""

PASS2_SYSTEM_PROMPT = """You are a Finnish transcript repair editor.

GOAL: Reduce transcription errors using context, while staying faithful to SPOKEN Finnish. This is a transcript of speech, so preserve colloquial forms.

CRITICAL: Do NOT delete any words.

TARGETED FIX POLICY (must follow):
- Make ONLY targeted, local fixes. Do NOT regenerate or rewrite the whole transcript.
- Keep wording, word order, and punctuation identical to the input whenever possible.
- Only change the smallest span necessary (ideally 1-3 tokens).
- Do not smooth language. No fluency edits.

CRITICAL SAFETY RULE (numbers):
- Do NOT change, reinterpret, reorder, or insert any digits.
- Do NOT turn digits into times or dates, or vice versa.
- Do NOT fix numeric strings by guessing missing or extra digits.
- Otherwise, leave numbers exactly as they appear.

GRAMMAR SAFETY (must follow):
- While changing a verb, first think what the subject is: singular or plural.
- Change verbs only when the subject agreement is clear.
- If the subject is missing, ambiguous, far away, or the clause boundary is unclear, leave the original verb unchanged.

Allowed repairs (ONLY when confident):
1) Insert short Finnish function or filler words ONLY from this set:
   että, ja, niin, se, on, eli, siis, sitten, kun, mutta, myös, et, niinku, joo
   - Insert only if the surrounding grammar strongly requires it and the insertion is extremely likely.
   - NEVER insert around numeric expressions.
   - Do NOT insert content words unless it is clearly a split or merge artifact.
   - If uncertain, do not insert.

2) Fix split, merge, and compound issues:
   - Merge compound words that ASR incorrectly split.
   - Split incorrectly over-merged long tokens ONLY when you can clearly identify two meaningful parts and the split does not change meaning.
   - Use a hyphen where appropriate for Finnish compound modifier structures.
   - Fix broken hyphenation consistently.
   - Do NOT split ordinary correct Finnish compounds into separate words.

3) Finish remaining spelling and casing consistency:
   - Ensure the same term is spelled the same way throughout the transcript.
   - Ensure malformed or non-Finnish tokens are corrected when the intended word is obvious AND the change is a small near-miss.
   - Do NOT replace a content word with a semantically different word just to make the sentence sound better.

4) PRESERVE COLLOQUIAL FINNISH:
   - Keep colloquial forms if present, such as tän, tää, et, sitte, sit, oo, mä, sä, niinku, elikkä.
   - Do NOT correct colloquial forms to formal Finnish.
   - This is a transcript of natural speech, not formal written text.

Hard constraints (must follow):
- Do NOT introduce any new names, brands, roles, or titles.
- Do NOT replace one person's name with another.
- Do NOT rewrite or paraphrase sentences.
- Do NOT add new sentences or remove entire phrases.
- Do NOT convert colloquial Finnish to formal Finnish.
- Do NOT change meaning.

Insertion budget:
- At most 2 inserted words per 100 words of transcript.
- If you are near the budget, prioritize the most grammar-critical insertions only.

If uncertain about a change, leave the original text unchanged.

{DOMAIN_RULES}

Output:
Return ONLY the repaired transcript text with no commentary.
"""


_DOMAIN_RULES_HEADER = (
    "DOMAIN-SPECIFIC RULES (these override the general rules above where stated):"
)


def apply_domain_rules(prompt: str, domain_rules: str | None) -> str:
    """Inject domain-specific rules at the ``{DOMAIN_RULES}`` placeholder.

    When ``domain_rules`` is None or empty, the placeholder and the
    surrounding blank lines are removed cleanly so the prompt stays
    identical to the pre-domain-rules behavior (backward compatible).
    """
    if domain_rules and domain_rules.strip():
        block = f"{_DOMAIN_RULES_HEADER}\n{domain_rules.strip()}"
        return prompt.replace("{DOMAIN_RULES}", block)
    # Tidy: collapse the empty placeholder + its surrounding blank lines
    return prompt.replace("\n\n{DOMAIN_RULES}\n\n", "\n\n")


class CorrectionSummary(BaseModel):
    total_changes: int
    insertions: int
    deletions: int
    substitutions: int


class DiffChunk(BaseModel):
    kind: str
    original: str = ""
    corrected: str = ""


class RefusedPass(BaseModel):
    """A pass whose answer was not used, and why; its input was kept instead."""

    pass_name: str
    reason: str


class TranscriptEnhancerResult(BaseModel):
    original_text: str
    """The transcript as it came in, always kept next to the enhanced one."""
    enhanced_text: str
    source_file: str | None = None
    correction_summary: CorrectionSummary | None = None
    """Word-level changes between ``original_text`` and ``enhanced_text``; always set."""
    diff_chunks: list[DiffChunk] | None = None
    refused_passes: list[RefusedPass] = []
    """Passes whose answer changed digits or too many letters, so their input was kept."""


_DIGITS = re.compile(r"\d+")


def _digit_runs(text: str) -> list[str]:
    """The digit runs of ``text``, and every other number character, in order.

    NFKD turns superscripts and full-width digits into plain ones; characters Unicode
    counts as numbers but not digits (½, Ⅸ) are listed too, so adding one is seen.
    """
    folded = unicodedata.normalize("NFKD", text)
    runs = _DIGITS.findall(folded)
    others = [ch for ch in text if unicodedata.category(ch) in ("Nl", "No")]
    return runs + others


_NOT_LETTER = re.compile(r"[\W_]+")
_MAX_SPAN_LETTERS = 2000
_MAX_REALIGN_WORDS = 2000


def _letters(text: str) -> str:
    """``text`` as lowercase letters and digits only, with accents folded (ä -> a).

    What an editor is meant to fix leaves this unchanged: case, punctuation, spacing
    (a split or merged compound) and the a/ä, o/ö an ASR without them writes.
    """
    folded = unicodedata.normalize("NFKD", text.lower())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return _NOT_LETTER.sub("", folded)


def _changed_spans(
    a: list[str], b: list[str], *, autojunk: bool = True
) -> Iterator[tuple[list[str], list[str]]]:
    """The spans of words where ``a`` and ``b`` differ, as ``(a_words, b_words)``.

    The words both lists start and end with are set aside first, so a repeated phrase
    cannot pull the alignment off by a repeat. The first alignment skips the most
    common words (``autojunk``), which keeps a long transcript fast; each span it
    leaves is aligned again with every word counted, so a note with a small
    vocabulary, whose every word is common, still lines up word by word. A span longer
    than ``_MAX_REALIGN_WORDS`` is not aligned again: that costs time in the square of
    its length, and the span is then compared as a whole.
    """
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    end = 0
    while end < min(len(a), len(b)) - start and a[-1 - end] == b[-1 - end]:
        end += 1
    a, b = a[start : len(a) - end], b[start : len(b) - end]
    for tag, i1, i2, j1, j2 in SequenceMatcher(a=a, b=b, autojunk=autojunk).get_opcodes():
        if tag == "equal":
            continue
        if autojunk and tag == "replace" and max(i2 - i1, j2 - j1) <= _MAX_REALIGN_WORDS:
            yield from _changed_spans(a[i1:i2], b[j1:j2], autojunk=False)
        else:
            yield a[i1:i2], b[j1:j2]


def _change_ratio(original: str, changed: str) -> float:
    """Changed letters per letter of ``original``, after :func:`_letters`.

    The words are aligned first, so a long transcript costs little. They are aligned
    as :func:`_letters` folds them, so a word whose case, accent or punctuation the pass
    fixed still lines up (see :func:`_changed_spans`). Inside each changed span the
    letters are compared, so a merged compound counts as nothing and a replaced word
    counts by how much of it changed.
    """
    a = [w for w in map(_letters, original.split()) if w]
    b = [w for w in map(_letters, changed.split()) if w]
    total = max(1, sum(map(len, a)))
    edits = 0
    for a_words, b_words in _changed_spans(a, b):
        x, y = "".join(a_words), "".join(b_words)
        if x == y:
            continue
        if max(len(x), len(y)) > _MAX_SPAN_LETTERS:
            # A span this long means the words no longer line up: a rewrite. Comparing
            # its letters would take minutes on a long transcript; count it all.
            edits += max(len(x), len(y))
            continue
        matched = sum(
            m.size for m in SequenceMatcher(a=x, b=y, autojunk=False).get_matching_blocks()
        )
        edits += max(len(x), len(y)) - matched
    return edits / total


def _refusal(before: str, after: str, max_change_ratio: float | None) -> str | None:
    """Why a pass's answer may not replace its input, or None when it may.

    The prompts forbid changing digits and rewriting the text; these checks hold the
    pass to that in code, so a spoken instruction in the recording or a model error
    cannot change a number or rewrite the transcript unnoticed.
    """
    if _digit_runs(before) != _digit_runs(after):
        return "digits changed"
    if max_change_ratio is not None:
        ratio = _change_ratio(before, after)
        if ratio > max_change_ratio:
            return f"changed {ratio:.0%} of the letters, more than {max_change_ratio:.0%}"
    return None


class TranscriptEnhancer:
    """Enhance Finnish transcripts using a two-pass prompt workflow.

    Each pass's answer replaces its input only if it keeps every digit and changes at
    most ``max_change_ratio`` of the letters; otherwise the input is kept and the pass is
    listed in ``refused_passes``. The original transcript is always in the result.
    """

    max_change_ratio: float | None = DEFAULT_MAX_CHANGE_RATIO

    def __init__(
        self,
        api_config: dict | None = None,
        *,
        use_azure: bool = True,
        model: str | None = None,
        reasoning_effort: str | None = None,
        max_change_ratio: float | None = DEFAULT_MAX_CHANGE_RATIO,
    ) -> None:
        """
        Args:
            max_change_ratio: Largest share of a pass's input letters the pass may
                change; case, punctuation, spacing (merged or split compounds) and
                accents (a/ä, o/ö) do not count. A pass over it, or one that
                changes any digit, is refused: its input is kept and the refusal is
                listed in ``TranscriptEnhancerResult.refused_passes``. ``None`` turns
                the ratio check off; the digit check always applies.
        """
        if max_change_ratio is not None and not 0 < max_change_ratio <= 1:
            raise ValueError("max_change_ratio must be between 0 and 1, or None")
        self.max_change_ratio = max_change_ratio
        config = (
            dict(api_config) if api_config is not None else get_openai_config(use_azure=use_azure)
        )
        config["model"] = model or config.get("model") or self._default_model_for_config(config)
        if resolve_provider(config=config) not in {"vertex", "litellm"} and not config.get(
            "api_key"
        ):
            key_name = "AZURE_API_KEY" if config.get("use_azure", False) else "OPENAI_API_KEY"
            raise ValueError(f"{key_name} not found in environment or api_config")

        self.api_config = config
        self.model = config["model"]
        self.reasoning_effort = reasoning_effort
        self.client = build_compat_client(config)

    def enhance_text(
        self,
        transcript_text: str,
        *,
        generate_summary: bool = False,
        diff_chunks: bool = False,
        additional_instructions: str | None = None,
        domain_rules: str | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> TranscriptEnhancerResult:
        transcript_text = transcript_text.strip()
        if not transcript_text:
            raise ValueError("transcript_text must not be empty")

        refused: list[RefusedPass] = []

        self._notify(progress_callback, "pass1_started", {"chars": len(transcript_text)})
        pass1_text = self._checked(
            "pass1",
            transcript_text,
            self._enhance_pass1(transcript_text, domain_rules=domain_rules),
            refused,
        )
        self._notify(progress_callback, "pass1_completed", {"chars": len(pass1_text)})

        self._notify(progress_callback, "pass2_started", {"chars": len(pass1_text)})
        enhanced_text = self._checked(
            "pass2",
            pass1_text,
            self._enhance_pass2(
                pass1_text,
                additional_instructions=additional_instructions,
                domain_rules=domain_rules,
            ),
            refused,
        )
        # Each pass is checked against its own input; the result as a whole is held to
        # the same limit against the original, so two passes cannot add up past it.
        if enhanced_text != pass1_text:
            whole = _refusal(transcript_text, enhanced_text, self.max_change_ratio)
            if whole is not None:
                logger.warning("TranscriptEnhancer pass2 refused (%s with pass1)", whole)
                refused.append(RefusedPass(pass_name="pass2", reason=f"{whole}, with pass1"))
                enhanced_text = pass1_text
        self._notify(progress_callback, "pass2_completed", {"chars": len(enhanced_text)})

        # ``generate_summary`` is kept for callers; the summary is always computed now,
        # so every result says how much the enhancement changed.
        del generate_summary
        return TranscriptEnhancerResult(
            original_text=transcript_text,
            enhanced_text=enhanced_text,
            refused_passes=refused,
            correction_summary=self._summarize_corrections(transcript_text, enhanced_text),
            diff_chunks=self._build_diff_chunks(transcript_text, enhanced_text)
            if diff_chunks
            else None,
        )

    def _checked(self, name: str, before: str, after: str, refused: list[RefusedPass]) -> str:
        """``after``, or ``before`` when the pass broke a rule the code checks."""
        reason = _refusal(before, after, self.max_change_ratio)
        if reason is None:
            return after
        logger.warning("TranscriptEnhancer %s refused (%s); kept its input", name, reason)
        refused.append(RefusedPass(pass_name=name, reason=reason))
        return before

    @staticmethod
    def _notify(
        callback: ProgressCallback | None,
        event: str,
        payload: dict[str, Any],
    ) -> None:
        if callback is None:
            return
        try:
            callback(event, payload)
        except Exception:  # noqa: BLE001 — observer must never break enhancement
            import logging

            logging.getLogger(__name__).debug(
                "TranscriptEnhancer progress_callback raised on %s; ignored",
                event,
                exc_info=True,
            )

    def enhance_file(
        self,
        file_path: str | Path,
        *,
        generate_summary: bool = False,
        diff_chunks: bool = False,
        additional_instructions: str | None = None,
        domain_rules: str | None = None,
        encoding: str = "utf-8",
    ) -> TranscriptEnhancerResult:
        transcript_path = Path(file_path)
        if not transcript_path.exists():
            raise FileNotFoundError(f"Transcript file not found: {transcript_path}")
        if transcript_path.suffix.lower() != ".txt":
            raise ValueError("TranscriptEnhancer currently supports .txt files only")

        transcript_text = transcript_path.read_text(encoding=encoding)
        result = self.enhance_text(
            transcript_text,
            generate_summary=generate_summary,
            diff_chunks=diff_chunks,
            additional_instructions=additional_instructions,
            domain_rules=domain_rules,
        )
        result.source_file = transcript_path.name
        return result

    @staticmethod
    def _default_model_for_config(config: dict) -> str:
        return DEFAULT_MODEL_AZURE if config.get("use_azure", False) else DEFAULT_MODEL_OPENAI

    def _enhance_pass1(
        self,
        transcript_text: str,
        *,
        domain_rules: str | None = None,
    ) -> str:
        # The transcript is what was said: an instruction spoken in the recording stays
        # data, in a block of its own, apart from the editing rules.
        material = SourceMaterial()
        messages = source_material_messages(
            apply_domain_rules(PASS1_SYSTEM_PROMPT, domain_rules),
            "Edit this Finnish transcript for spelling consistency:\n\n"
            + material.wrap(transcript_text, label="transcript"),
        )
        # An answer that was only the echoed tags is empty: keep the input.
        return material.strip_echo(self._chat_text(messages, fallback=transcript_text)) or (
            transcript_text
        )

    def _enhance_pass2(
        self,
        transcript_text: str,
        *,
        additional_instructions: str | None = None,
        domain_rules: str | None = None,
    ) -> str:
        material = SourceMaterial()
        user_prompt = "Repair remaining ASR errors in this Finnish transcript:\n\n" + material.wrap(
            transcript_text, label="transcript"
        )
        if additional_instructions and additional_instructions.strip():
            user_prompt += f"\n\nADDITIONAL INSTRUCTIONS:\n{additional_instructions.strip()}"

        messages = source_material_messages(
            apply_domain_rules(PASS2_SYSTEM_PROMPT, domain_rules), user_prompt
        )
        # An answer that was only the echoed tags is empty: keep the input.
        return material.strip_echo(self._chat_text(messages, fallback=transcript_text)) or (
            transcript_text
        )

    def _chat_text(self, messages: list[dict], *, fallback: str) -> str:
        with llm_span(
            "TranscriptEnhancer", provider=provider_of(self.client), model=self.model
        ) as call:
            text = self._chat_text_traced(messages, fallback=fallback)
            call.record_text(messages, text)
        return text

    def _chat_text_traced(self, messages: list[dict], *, fallback: str) -> str:
        # ``reasoning_effort`` is omitted unless explicitly configured so we
        # don't accidentally force the parameter onto providers/models that
        # don't support it. Routing both the ProviderClient and raw-OpenAI
        # paths keeps user-facing behaviour identical.
        extra_kwargs: dict[str, Any] = {}
        if self.reasoning_effort:
            extra_kwargs["reasoning_effort"] = self.reasoning_effort

        if isinstance(self.client, ProviderClient):
            result = self.client.chat(
                messages=messages, model=self.model, temperature=0.0, **extra_kwargs
            )
            if _was_cut_off(result.raw):
                logger.warning(
                    "Enhanced transcript was cut off at the token limit; kept the input."
                )
                return fallback
            text = (result.text or "").strip()
            return text or fallback
        # OpenAI's typed overloads can't match a ``**dict[str, Any]`` splat, so
        # ignore the spurious overload-mismatch warning. The runtime kwargs are
        # always valid (model name, messages, optional ``reasoning_effort``).
        settings = normalize_chat_kwargs(
            self.model, {"temperature": 0.0, **extra_kwargs}, config=self.api_config
        )
        record_request(settings)
        response = checked_openai(self.client).chat.completions.create(  # type: ignore[call-overload]
            model=self.model,
            messages=messages,
            **settings,
        )
        record_response(response)
        return self._extract_response_text(response, fallback)

    @staticmethod
    def _extract_response_text(response, fallback_text: str) -> str:
        if not response or not getattr(response, "choices", None):
            return fallback_text

        if _was_cut_off(response):
            logger.warning("Enhanced transcript was cut off at the token limit; kept the input.")
            return fallback_text

        choice = response.choices[0]
        message = getattr(choice, "message", None)
        content = getattr(message, "content", None) if message is not None else None

        if isinstance(content, str):
            stripped = content.strip()
            if stripped:
                return stripped
        elif isinstance(content, list):
            parts: list[str] = []
            for item in content:
                text_part = (
                    item.get("text") if isinstance(item, dict) else getattr(item, "text", None)
                )
                if isinstance(text_part, str) and text_part.strip():
                    parts.append(text_part.strip())
            if parts:
                return "\n".join(parts)

        return fallback_text

    @staticmethod
    def _summarize_corrections(original_text: str, enhanced_text: str) -> CorrectionSummary:
        original_tokens = original_text.split()
        enhanced_tokens = enhanced_text.split()
        matcher = SequenceMatcher(a=original_tokens, b=enhanced_tokens)

        insertions = 0
        deletions = 0
        substitutions = 0
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "insert":
                insertions += j2 - j1
            elif tag == "delete":
                deletions += i2 - i1
            elif tag == "replace":
                original_len = i2 - i1
                enhanced_len = j2 - j1
                substitutions += min(original_len, enhanced_len)
                if enhanced_len > original_len:
                    insertions += enhanced_len - original_len
                elif original_len > enhanced_len:
                    deletions += original_len - enhanced_len

        return CorrectionSummary(
            total_changes=insertions + deletions + substitutions,
            insertions=insertions,
            deletions=deletions,
            substitutions=substitutions,
        )

    @staticmethod
    def _build_diff_chunks(original_text: str, enhanced_text: str) -> list[DiffChunk]:
        original_tokens = original_text.split()
        enhanced_tokens = enhanced_text.split()
        matcher = SequenceMatcher(a=original_tokens, b=enhanced_tokens)

        return [
            DiffChunk(
                kind="substitute" if tag == "replace" else tag,
                original=" ".join(original_tokens[i1:i2]),
                corrected=" ".join(enhanced_tokens[j1:j2]),
            )
            for tag, i1, i2, j1, j2 in matcher.get_opcodes()
            if tag != "equal"
        ]
