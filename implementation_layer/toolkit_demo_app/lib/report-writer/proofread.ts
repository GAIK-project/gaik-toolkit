/**
 * Report Writer v2's optional Stage 4 (full-report proofreading): default instructions,
 * form state, validation, and proofread_log.json parsing.
 */

export const MAX_PROOFREAD_INSTRUCTIONS = 5000;

export const DEFAULT_PROOFREAD_INSTRUCTIONS = `(a) Formatting and proofreading:
- Fix typos, spelling, grammar, punctuation, broken words and clearly awkward phrasing.
- Fix obvious Markdown defects: broken subheadings, malformed bullet or numbered lists, broken tables, unbalanced bold/italic markers or code fences, stray template or prompt artifacts, and any duplicated section heading inside a section body.

(b) Whole-report coherence and section fit:
- Harmonize terminology, entity naming, tense, voice, capitalization, units and list formatting across sections so the report reads as one cohesive document.
- Smooth obvious cross-section seams, awkward transitions or verbatim repetition where one section repeats another unnecessarily, without dropping substantive findings.
- Ensure summary and recommendation sections use consistent names and terms with the technical sections they reference.`;

export interface ProofreadForm {
  on: boolean;
  instructions: string;
}

export const DEFAULT_PROOFREAD_FORM: ProofreadForm = {
  on: false,
  instructions: DEFAULT_PROOFREAD_INSTRUCTIONS,
};

export interface ProofreadEdit {
  search: string;
  replace: string;
  reason: string;
}

export interface ProofreadLog {
  applied: ProofreadEdit[];
  unresolved: ProofreadEdit[];
}

/** Validation message for editable proofreading instructions, or null when valid. */
export function proofreadProblem(instructions: string): string | null {
  if (instructions.trim().length > MAX_PROOFREAD_INSTRUCTIONS) {
    return `Keep proofreading instructions under ${MAX_PROOFREAD_INSTRUCTIONS} characters.`;
  }
  return null;
}

function isEdit(value: unknown): value is ProofreadEdit {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const o = value as Record<string, unknown>;
  return (
    typeof o.search === "string" &&
    typeof o.replace === "string" &&
    typeof o.reason === "string"
  );
}

/** Parse report/proofread_log.json, or return null when missing or malformed. */
export function parseProofreadLog(
  text: string | undefined,
): ProofreadLog | null {
  if (!text) return null;
  try {
    const parsed = JSON.parse(text) as Record<string, unknown>;
    if (
      !parsed ||
      typeof parsed !== "object" ||
      !Array.isArray(parsed.applied) ||
      !Array.isArray(parsed.unresolved)
    ) {
      return null;
    }
    return {
      applied: parsed.applied.filter(isEdit),
      unresolved: parsed.unresolved.filter(isEdit),
    };
  } catch {
    return null;
  }
}
