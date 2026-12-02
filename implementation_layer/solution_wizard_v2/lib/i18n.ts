// Cookie-based i18n (fi/en), works in server rendering.
// The locale is stored in a cookie and read in server components via getI18n().
// Switching happens via a server action (app/locale-actions.ts) + LocaleSwitcher.

import { cookies } from "next/headers";
import { BACKGROUND_SENTENCES, PACE_SENTENCES } from "./chat-background";

export const LOCALES = ["fi", "en"] as const;
export type Locale = (typeof LOCALES)[number];
export const DEFAULT_LOCALE: Locale = "fi";
export const LOCALE_COOKIE = "gaik_locale";

// BCP-47 tag per locale for date formatting.
export const DATE_LOCALE: Record<Locale, string> = {
  fi: "fi-FI",
  en: "en-GB",
};

export const LOGIN_ERROR_CODES = ["credentials", "unavailable", "signup", "pending"] as const;
export type LoginErrorCode = (typeof LOGIN_ERROR_CODES)[number];
export const LOGIN_MESSAGE_CODES = ["signed-up"] as const;
export type LoginMessageCode = (typeof LOGIN_MESSAGE_CODES)[number];

export type Dict = {
  /** The dictionary's own language. */
  locale: Locale;
  appName: string;
  signOut: string;

  // ==== lane:shell ====
  /**
   * What the user does now and where, one sentence per step (1–13). "{flow}",
   * "{json}" and "{poc}" are filled with the workspace tab names.
   */
  nowSteps: string[];
  /**
   * Gate 3 once a test run has succeeded; nowSteps has the line before one.
   * "{approve}" and "{request}" are the decision bar's two buttons.
   */
  nowGate3Run: string;
  /** Gate 3 when the package changed after the run that succeeded: a new run comes first. */
  nowGate3Changed: string;
  /** The last step once Gate 4 is approved, and the same before any test run has succeeded. */
  nowDone: string;
  nowDoneNoRun: string;
  /** A gate before the last that is already approved: {n}. */
  nowGateApproved: string;
  /** Each gate's business topic, Gate 1–4. */
  gateTopics: string[];
  /**
   * Each gate's decision, in the same words wherever it is asked: its row in
   * the timeline, the approve button under the workspace and the one under the
   * wizard's reply in the chat.
   */
  gateDecisions: string[];
  /** The approve button on a phone, where the gate's own label does not fit. */
  gateApproveShort: string;
  /** What approving leads to: the approve button's description and hover hint. */
  gateApproveNotes: string[];
  /** What the user checks when approving each gate, two or three points. */
  gateChecks: string[][];
  gateChecksTitle: string;
  /** The chip of a chat reference to a gate: {n} and {topic}. */
  gateChip: string;
  gateRequestChanges: string;
  /** The line a change request at a pending gate starts with: {n} and {topic}. */
  gateRequestPrefix: string;
  /** The small button under an approved stage in the timeline. */
  gateChange: string;
  /** Its accessible name: {topic}. */
  gateChangeLabel: string;
  /** The line a change to an approved stage starts with: {n} and {topic}. */
  gateChangePrefix: string;
  /** "Change" on an approved stage asks before it reopens the gate: {n}. */
  gateReopen: {
    question: string;
    confirm: string;
    cancel: string;
    working: string;
    busy: string;
    failed: string;
  };
  /** Above the workspace while a reopened gate waits: {n} and {topic}. */
  gateReopenedByUser: string;
  gateReopenedByWizard: string;
  /** The server reopened it: a chat turn changed what the gate had approved. */
  gateReopenedByChange: string;
  /** Shown in the decision bar while the gate stands rejected. */
  gateRejected: string;
  /** Why Gate 3 cannot be approved now: the result on the PoC tab is an earlier package's. */
  gateStaleResult: string;
  /** Beside the approval under the wizard's reply: points at the decision bar. */
  gateShowMe: string;
  gateShowMeName: string;
  /** Compact dismissible Gate 2 action panel beside the structure (#251). */
  gatePanelDismiss: string;
  gatePanelShow: string;
  gatePanelWaiting: string;
  /** The fields in the decision bar for what Gate 1 still lacks. */
  gate1Answer: {
    notKnown: string;
    /** The choice's accessible name: {item}. */
    notKnownItem: string;
    send: string;
    working: string;
    failed: string;
    /** The chat turn the answers become: a first line, then one line per item. */
    messageIntro: string;
    /** {item} and {answer}. */
    messageAnswer: string;
    /** {item}. */
    messageNotKnown: string;
  };
  /** The control beside a Gate 1 item that opens a field under it. */
  changeHere: {
    change: string;
    /** Its accessible name: {item}. */
    item: string;
    field: string;
    send: string;
    cancel: string;
    working: string;
    failed: string;
  };
  /** Name and message prefix for one assumption: {n} and {text}. */
  asmChip: string;
  asmPrefix: string;
  /** Message prefix for one business-context item: {field} and {text}. */
  bcPrefix: string;
  // ==== end lane:shell ====

  // ==== lane:tabs ====
  /** Screen-reader word on the tab of the session's current phase. */
  wsTabNow: string;
  /** Screen-reader word on the PoC tab before Gate 2 is approved. */
  wsTabLocked: string;
  planEdit: string;
  /** The Blueprint tab's edit control, at the end of the tab row. */
  planEditBlueprint: string;
  /** Beside "Muokkaa blueprintia" from the PoC step on: what a change costs. */
  blueprintEditCost: string;
  /** In the steps' place while the blueprint is still the draft a new session starts with. */
  planPreparing: string;
  /** In its place once the output fields are listed above it: only the steps are still to come. */
  planPreparingSteps: string;
  /** Title of a step's drag handle while there is nothing to reorder. */
  wsFormDragOnly: string;
  /** A business-context item the wizard has not recorded: the control, its name ({item}), the field and the message prefix ({field}). */
  bcAdd: string;
  bcAddItem: string;
  bcAddField: string;
  bcAddPrefix: string;
  planDone: string;
  /** The icon button on each step card that opens the chat about that step. */
  planAskInChat: string;
  /** Chip label of a step reference in the chat: {n} and {name}. */
  planStepRefLabel: string;
  /** First line of the chat message about a step: {n}, {id} and {name} (quoted on one line). */
  planStepRefPrefix: string;
  planDetails: string;
  pocLocked: string;
  pocPackageDetails: string;
  pocRegenConfirm: string;
  pocRegenReplace: string;
  pocCancel: string;
  pocResultEmpty: string;
  pocResultYes: string;
  pocResultNo: string;
  /** An empty list in a result, apart from a missing value (a dash). */
  pocResultEmptyList: string;
  /** A 0-1 confidence as a percentage: {n}. */
  pocResultPercent: string;
  pocResultNeedsReview: string;
  pocResultShow: string;
  pocResultHide: string;
  /** The download button of one output file: {name}. */
  pocResultDownloadFile: string;
  // ==== end lane:tabs ====

  // ==== lane:editors ====
  /** Workflow tab and Blueprint form. */
  bpmnFitView: string;
  /** The diagram at the size of the window, and back. */
  flowFullView: string;
  flowFullViewExit: string;
  /** The minimap over the BPMN canvas, for a screen reader. */
  bpmnMinimap: string;
  /** Toggle on the BPMN canvas: draw the data objects, or a compact diagram without them. */
  bpmnShowData: string;
  /** "Reset layout" on the BPMN canvas: the places the user gave shapes and flows are dropped, after a confirmation. */
  bpmnResetLayout: string;
  bpmnResetLayoutTitle: string;
  bpmnResetLayoutBody: string;
  bpmnResetLayoutConfirm: string;
  bpmnResetLayoutDone: string;
  bpmnPaletteAddTask: string;
  bpmnPaletteConnect: string;
  bpmnPadRename: string;
  bpmnPadDelete: string;
  /** A step's context pad: a new step right after it. */
  bpmnPadAppend: string;
  /** A step's context pad: one place earlier or later in the process. */
  bpmnPadMoveEarlier: string;
  bpmnPadMoveLater: string;
  /** A greyed move: "{user}" uses data "{maker}" makes. */
  bpmnMoveBlockedByData: string;
  /** A step's context pad: draw a line from it to another step. */
  bpmnPadConnect: string;
  /** Over an element the blueprint draws from elsewhere (start, gateway, lane, data): why it is not edited here. */
  bpmnDerivedElement: string;
  /** Under the canvas when there is no wizard_api to send edits to: read only. */
  bpmnNeedsWizardApi: string;
  /** Under the canvas while the agent has not written its blueprint yet: read only until then. */
  bpmnNeedsDraft: string;
  /** Refused edits: the undo's version is no valid blueprint any more; the edit is too large. */
  bpmnCannotUndo: string;
  bpmnTooLarge: string;
  /** Refusals of a save from the form, the flow view or the canvas, by the code wizard_api sends (lib/blueprint-ops `refusalText`). */
  opRefusalUnsupportedEdit: string;
  opRefusalNotFound: string;
  opRefusalLastStep: string;
  opRefusalUnknownStep: string;
  /** A kept rename whose step was removed elsewhere meanwhile: "{name}" is the typed name. */
  bpmnRenameStepGone: string;
  /** The same for a kept description: the step it was typed for was removed elsewhere. */
  bpmnEditStepGone: string;
  /** A type kept for a step that is a decision on the newer version: it is not sent. */
  bpmnTypeStepIsDecision: string;
  /** A step's context pad, and the title of the menu of step types it opens. */
  bpmnPadChangeType: string;
  /** The step panel: the description field, its count ("{n}" of "{max}" characters), and how a field saves. */
  bpmnStepDescription: string;
  bpmnStepDescriptionCount: string;
  bpmnStepSaveHint: string;
  /** The step panel: an AI step without a component. */
  bpmnStepNeedsComponent: string;
  /** Lanes: the palette's "Add lane", the name a new lane starts with, a lane's context pad. */
  bpmnPaletteAddLane: string;
  bpmnNewLaneName: string;
  bpmnPadRenameLane: string;
  bpmnPadRemoveLane: string;
  /** A lane that steps are in is not removed. */
  bpmnLaneInUse: string;
  /** Business decisions: a step's pad ("a decision after it"), a decision gateway's pad (edit, remove). */
  bpmnPadAddDecision: string;
  bpmnPadEditDecision: string;
  bpmnPadRemoveDecision: string;
  /** The branch dialog (components/bpmn-branch-dialog): its titles, fields and buttons. */
  bpmnDecisionAddTitle: string;
  bpmnDecisionEditTitle: string;
  /** Under the title: what a decision is, and how many branches it has ("{min}" to "{max}"). */
  bpmnDecisionHelp: string;
  bpmnDecisionName: string;
  /** "Branch {n}": a branch's group of fields. */
  bpmnDecisionBranch: string;
  bpmnDecisionCondition: string;
  bpmnDecisionTarget: string;
  /** The target that ends the process as done, when nothing follows the end. */
  bpmnDecisionEnd: string;
  bpmnDecisionStopNote: string;
  /** The same, when the end passes the PDF report and the delivery (send task) first. */
  bpmnDecisionEndReportDelivery: string;
  bpmnDecisionEndReport: string;
  bpmnDecisionEndDelivery: string;
  /** Under a branch to the end: what it passes, and where an ending without a result goes. */
  bpmnDecisionEndNoteReportDelivery: string;
  bpmnDecisionEndNoteReport: string;
  bpmnDecisionEndNoteDelivery: string;
  bpmnDecisionEndNoteSuccess: string;
  bpmnDecisionEndReportComplete: string;
  bpmnDecisionEndReportConditional: string;
  bpmnDecisionEndDeliveryComplete: string;
  bpmnDecisionEndDeliveryConditional: string;
  bpmnDecisionAddBranch: string;
  bpmnDecisionRemoveBranch: string;
  /** Every branch leads to one place: the decision decides nothing. */
  bpmnDecisionSameTarget: string;
  bpmnDecisionSave: string;
  bpmnDecisionCancel: string;
  /** An edit refused because it would make the process loop back to an earlier step. */
  bpmnLoopRefused: string;
  /** Rework and rejection paths: a step's pad ("add one"), a path's pad (edit, remove). */
  bpmnPadAddRework: string;
  bpmnPadEditRework: string;
  bpmnPadRemoveRework: string;
  /** The path dialog (BpmnReworkDialog in components/bpmn-branch-dialog): its titles, fields and buttons. */
  bpmnReworkAddTitle: string;
  bpmnReworkEditTitle: string;
  /** Under the title: what a rework or rejection path is. */
  bpmnReworkHelp: string;
  bpmnReworkName: string;
  bpmnReworkCondition: string;
  /** The outcome select: back to a step ("{step}"), or the end. */
  bpmnReworkOutcome: string;
  bpmnReworkBackTo: string;
  bpmnReworkEnd: string;
  bpmnReworkSave: string;
  /** Data objects: a data object's pad (rename it in place, draw a line to a step). */
  bpmnPadRenameDataObject: string;
  bpmnPadConnectData: string;
  /** Refused data object edits: another step makes it; the only step that makes a used one; a link the step has. */
  bpmnDataSecondProducer: string;
  bpmnDataStillUsed: string;
  bpmnDataAlreadyLinked: string;
  /** Refused: the link's removal would leave a generated data object no step that makes it. */
  bpmnDataOnlyProducer: string;
  /** The step panel's lane select, and its entry for the lane of the step's type. */
  bpmnStepLane: string;
  bpmnStepLaneDefault: string;
  /** Takes back the last change to the blueprint (wizard_api's undo). */
  bpmnUndo: string;
  bpmnUndone: string;
  bpmnNothingToUndo: string;
  /** An edit refused while the wizard writes its reply. */
  bpmnAgentBusy: string;
  /** An edit refused for one field: "{field}" in plain words (blueprintFieldNames). */
  bpmnOpRefusedField: string;
  bpmnOpRefused: string;
  /** A refusal with reason data_order: a step would come before the step that makes its data. */
  bpmnDataOrderRefused: string;
  /** The connect tool let go on a box no line can go to. */
  bpmnConnectRefused: string;
  /** The connect tool let go from a data object on anything but a step. */
  bpmnConnectRefusedData: string;
  /** An arrow picked that the blueprint draws: it has no tools. */
  bpmnDerivedFlow: string;
  /** The properties of a box the generator draws by itself: why, by its kind. */
  bpmnDerivedPdf: string;
  bpmnDerivedSend: string;
  bpmnDerivedApproval: string;
  /** The chat message about such a box starts with this: {name}, quoted. */
  bpmnDerivedChatPrefix: string;
  /** Under an editable canvas, on one line: each change saves at once, and Undo. */
  bpmnEditHelp: string;
  /** A refused edit's field in plain words, keyed by its last name (lib/blueprint-field-names). */
  blueprintFieldNames: Record<string, string>;
  /** After a save of the diagram: saved, and when the wizard hears of it. */
  bpmnSaved: string;
  /** "{n}": the step's number in the process. */
  bpmnStepTitle: string;
  editorRetry: string;
  flowViewLabel: string;
  flowViewDiagram: string;
  flowViewList: string;
  /** "{name}": the step's name. */
  stepChatAsk: string;
  stepChatButton: string;
  /** The same button in a narrow list of steps; its full name is stepChatAsk. */
  stepChatShort: string;
  /** "{n}", "{name}": the chip above the chat's input. */
  stepChatLabel: string;
  /** "{n}", "{id}", "{name}": the line the message to the wizard starts with. */
  stepChatPrefix: string;
  formUnsavedStepName: string;
  formUnsavedName: string;
  formStepDeleted: string;
  formUndo: string;
  formTechDetails: string;
  formKeepMine: string;
  formTakeNewer: string;
  /** Beside "Done" when the form stays open on a draft it could not save. */
  formDoneUnsaved: string;
  /** In an open step of the Blueprint form: one place up or down in the process. */
  formMoveStepUp: string;
  formMoveStepDown: string;
  // ==== end lane:editors ====

  // ==== workflow flow view ====
  /** The Workflow tab's simple flow (components/workflow-flow-view). */
  flowViewBpmn: string;
  flowCanvasLabel: string;
  flowAskWizard: string;
  flowAddStepAfter: string;
  flowAddReviewAfter: string;
  flowNewStepName: string;
  /** On the arrow that leaves a review with two outcomes. */
  flowOutcomeApproved: string;
  /** "{n}": the step an approval goes on to. Read out with the review, not shown. */
  flowOutcomeNext: string;
  flowOutcomeDone: string;
  flowSaveNote: string;
  flowOutcomeEnds: string;
  /** "{n}": the step a rejection returns to. */
  flowOutcomeReturns: string;
  /** On the canvas when editing is off: why, and what to do instead. */
  flowLocked: string;
  /** Closes the diagram for edits again after "Muokkaa kaaviota". */
  flowEditDone: string;
  /** Why "Lopeta muokkaus" waits. */
  flowEditDoneWaits: string;
  /** Under the simple flow once "Muokkaa kaaviota" has opened it: how its edits are kept. */
  flowEditHelp: string;
  flowChangedElsewhere: string;
  /** The diagram was drawn again from a version the wizard wrote in the chat. */
  flowUpdatedFromChat: string;
  /** The same for a version written elsewhere (another window). */
  flowUpdatedElsewhere: string;
  /** After either of the two above: "{n}" is the session's active blueprint version. */
  flowBlueprintVersion: string;
  // ==== end workflow flow view ====

  // ==== lane:chat ====
  /** Answer one requirement point in the chat, from the checklist. */
  gatheringAsk: string;
  /** The reference chip for a point: {n} and {question}. */
  gatheringAskChip: string;
  /** The line the answer starts with: {n} and {question} (quoted on one line). */
  gatheringAskPrefix: string;
  // ==== end lane:chat ====

  // login
  loginSubtitle: string;
  /** On the sign-in page: the wizard is an AI assistant (AI Act art. 50(1)). */
  loginAiNotice: string;
  devHintPre: string;
  devHintPost: string;
  email: string;
  password: string;
  login: string;

  // the sessions in the sidebar
  privacyLink: string;
  helpLink: string;
  /** The link back to the GAIK toolkit's demos, on the sign-in page and in the account menu. */
  gaikDemosLink: string;
  /** Sign-in page, Supabase sign-in: where to make an account. */
  signUpInDemo: string;
  pocInputReminder: string;
  exportSessionOpen: string;
  searchSessions: string;
  searchSessionsPlaceholder: string;
  /** "{q}" is the search. */
  noSearchResults: string;
  clearSearch: string;
  dayToday: string;
  dayYesterday: string;
  dayThisWeek: string;
  dayEarlier: string;
  deleteSessionOpen: string;
  deleteSessionTitle: string;
  deleteSessionBody: string;
  deleteSessionConfirmLabel: string;
  deleteSessionConfirm: string;
  deleteSessionCancel: string;
  deleteSessionMismatch: string;
  deleteSessionBusy: string;
  deleteSessionProtected: string;
  deleteSessionFailed: string;
  // the shell: the sidebar with the sessions and the signed-in user
  sidebarLabel: string;
  sessionsNav: string;
  newSession: string;
  sidebarCollapse: string;
  sidebarExpand: string;
  sidebarClose: string;
  /** A row's menu button; "{title}" is the session's name. */
  sessionActions: string;
  renameSession: string;
  renameFailed: string;
  exportSessionShort: string;
  noSessions: string;
  sessionsLoadFailed: string;
  accountLabel: string;
  /** The language choice's name in the account menu. */
  languageLabel: string;
  /** The first message could not start a session; it stays in the field. */
  startFailed: string;
  /** The account has started as many sessions as it may (429 session_limit). */
  sessionLimit: string;
  /**
   * Asked as a session starts: may its usage data, and the text of its messages
   * and replies, be stored for monitoring. A change to what `title` and `body`
   * say is stored needs a new RECORDING_NOTICE_VERSION (lib/recording-notice.ts).
   */
  recordingChoice: {
    title: string;
    body: string;
    allow: string;
    decline: string;
    failed: string;
    waiting: string;
    /** The session already had the other answer: which one stands. */
    inForceStored: string;
    /** It stands, and was given to a wording that says message text is stored too. */
    inForceStoredText: string;
    /** It stands, and was given to a wording this app does not know: nothing is said of the text. */
    inForceStoredUnknown: string;
    inForceNotStored: string;
  };
  sessionNotFound: string;
  done: string;
  step: string;
  /** The name a session gets when it is started without one. */
  untitledSession: string;
  updated: string;

  // wizard
  chat: string;
  chatPlaceholder: string;
  chatGreeting: string;
  /** Always shown under the chat title: the replies come from an AI (AI Act art. 50(1)). */
  chatAiNotice: string;
  /** Read out by screen readers before each assistant message. */
  chatAssistantLabel: string;
  chatInputPlaceholder: string;
  chatSend: string;
  chatMockReplyPre: string;
  chatMockReplyPost: string;
  workspace: string;
  activeBlueprint: string;
  phaseUpper: string;
  workspacePlaceholder: string;
  wsTabFlow: string;
  wsTabJson: string;
  wsTabPoc: string;
  wsBlueprintGoal: string;
  wsStepAi: string;
  wsStepHuman: string;
  wsStepIo: string;
  wsBpmnLoading: string;
  wsBpmnError: string;
  wsStepList: string;
  wsBpmnSaving: string;
  wsBpmnSaveError: string;
  wsBpmnSaved: string;
  wsBpmnZoomIn: string;
  wsBpmnZoomOut: string;
  wsBpmnToolbar: string;
  wsBpmnPropertiesName: string;
  wsBpmnPropertiesType: string;
  wsBpmnPropertiesClose: string;
  /** Readable names for the BPMN element types the editor shows. */
  wsBpmnTypeNames: Record<string, string>;
  /** After a diagram save: the PoC package was built from the earlier blueprint. */
  wsSavedPocNote: string;
  wsJsonSaving: string;
  wsJsonSaveError: string;
  wsJsonSaved: string;
  wsJsonInvalid: string;
  wsJsonChangedElsewhere: string;
  /** A full save refused as no valid blueprint (invalid_draft): "{field}" is where. */
  wsJsonInvalidDraft: string;
  /** A full save refused for a section only the wizard writes (readonly_section): "{field}". */
  wsJsonReadonlySection: string;
  // ==== full blueprint view (components/full-blueprint-view) ====
  bpViewLabel: string;
  /** The Blueprint tab's two views: the form and its read view of the steps, and the whole draft. */
  bpViewSteps: string;
  bpViewFull: string;
  fullBpLoading: string;
  /** Without wizard_api (mock mode) there is no full draft to show. */
  fullBpNeedsApi: string;
  fullBpNoDraft: string;
  fullBpLoadError: string;
  fullBpDownload: string;
  fullBpAdvanced: string;
  fullBpEditorLabel: string;
  /** Beside a section only the wizard writes. */
  fullBpReadonly: string;
  fullBpEditHelp: string;
  /** A change in a read-only part of the JSON view was left out. */
  fullBpLockedEdit: string;
  fullBpSave: string;
  fullBpCancel: string;
  /** "{line}", "{column}": where the JSON goes wrong. */
  fullBpParseError: string;
  fullBpNotObject: string;
  /** "{field}" in plain words (fieldName), "{message}" the server's. */
  fullBpRefused: string;
  fullBpChangedElsewhere: string;
  fullBpReload: string;
  fullBpKeepEditing: string;
  /** After "keep editing" over a newer draft: what the next save does. */
  fullBpKeptEditing: string;
  fullBpAgentBusy: string;
  /** "{sections}": the sections both the newer draft and the user's text changed, in plain words. */
  fullBpConflict: string;
  /** Leaving "Full blueprint" with text not saved in its editor: asked first. */
  bpViewLeaveAsk: string;
  bpViewLeaveStay: string;
  bpViewLeaveDiscard: string;
  fullBpUnchanged: string;
  /** Over the server's warnings and what the wizard completes after a save. */
  fullBpAttention: string;
  wsFormName: string;
  wsFormDescription: string;
  wsFormSteps: string;
  wsFormStepType: string;
  wsFormStepComponent: string;
  wsFormStepComponentNone: string;
  wsFormStepDescription: string;
  wsFormAddStep: string;
  wsFormRemoveStep: string;
  wsFormDragStep: string;
  wsFormDevJson: string;
  wsFormEmptySteps: string;
  wsFormTypeHint: string;
  wsFormComponentHint: string;
  wsFormExpandStep: string;
  wsFormCollapseStep: string;
  wsFormStepSettings: string;
  wsFormSettingAdd: string;
  wsFormSettingRemove: string;
  wsFormSettingKeyPlaceholder: string;
  wsFormSettingValuePlaceholder: string;
  planComponentLabel: string;
  planSettingsLabel: string;
  planHiddenSettingsOne: string;
  planHiddenSettingsMany: string;
  planEmptySteps: string;
  /** The output fields the wizard agreed, read-only on the Blueprint tab. */
  planSchema: {
    title: string;
    /** Beside the title: {n} fields. */
    countOne: string;
    countMany: string;
    required: string;
    /** A field's type as a word. */
    types: Record<"text" | "enum" | "date" | "number" | "boolean", string>;
    /** In front of an enum field's values. */
    allowed: string;
  };
  /** The output fields edited where they are listed; the change goes to the wizard as a chat turn. */
  planSchemaEdit: {
    edit: string;
    name: string;
    type: string;
    /** An enum field's values, typed with commas between them. */
    values: string;
    add: string;
    /** A row's remove button: {name}. */
    remove: string;
    /** What "remove" calls a row that has no name yet. */
    unnamed: string;
    problems: Record<"name" | "duplicate" | "values", string>;
    /** The chat turn: a first line, then one line per field ({name}, {details}, {type}, {values}). */
    message: {
      intro: string;
      add: string;
      change: string;
      remove: string;
      renamed: string;
      type: string;
      required: string;
      optional: string;
      values: string;
    };
  };
  /** The specification step's field list; a type and "required" read as in planSchema. */
  specFields: {
    title: string;
    /** Before the wizard and the user have agreed any field. */
    empty: string;
    allowed: string;
    missing: string;
    leftEmpty: string;
    /** {value} */
    defaultValue: string;
    noDefault: string;
    rule: string;
  };
  /** Plain-language extraction rules proposal in the workspace (#251). */
  extractionProposal: {
    heading: string;
    headingTicket: string;
    example: string;
    missing: string;
    leftEmpty: string;
    defaultValue: string;
    noDefault: string;
    approve: string;
    approving: string;
    approveMessage: string;
    requestChanges: string;
    chip: string;
    requestPrefix: string;
    technicalDetails: string;
    technicalFieldId: string;
    technicalPrompt: string;
    technicalSchema: string;
    sendFailed: string;
  };
  pocRun: string;
  pocRunHint: string;
  pocRunning: string;
  pocRerun: string;
  pocRunSandbox: string;
  pocRunning2: string;
  pocPhasePending: string;
  pocPhaseRunning: string;
  pocPhaseSucceeded: string;
  /** In place of pocPhaseSucceeded when the run finished with warnings. */
  pocPhaseWarnings: string;
  /** In place of pocPhaseSucceeded while the result is, or may be, an earlier package's. */
  pocResultStale: string;
  pocPhaseFailed: string;
  pocPhaseTimeout: string;
  pocRunError: string;
  pocRunInterrupted: string;
  pocRunBusy: string;
  pocRunAgain: string;
  pocRefineHint: string;
  pocLogNoBackend: string;
  pocIdle: string;
  /** The run step, while the first test run is about to start by itself. */
  pocAutoRun: string;
  /** The run step while the package check runs with chosen files ({files}). */
  pocAutoRunCheckingWithFiles: string;
  /** The run step immediately after upload while the auto-run is queued ({files}). */
  pocAutoRunQueued: string;
  /** The run step, when the package is ready but has no test material. */
  pocAutoRunNeedsInput: string;
  /** The same, where only the wizard's example is there to run on ({files}). */
  pocAutoRunNeedsOwnInput: string;
  /** Some expected input modalities are still missing ({missing}). */
  pocAutoRunMissingSlots: string;
  /** Plain-language progress stages shown near the PoC result during a run (#252). */
  pocProgress: {
    queued: string;
    starting: string;
    transcribing: string;
    enhancing: string;
    parsing: string;
    extracting: string;
    validating: string;
    finalizing: string;
    working: string;
    logSummary: string;
  };
  /** The run in view read other test material than what is listed now. */
  pocResultInputsChanged: string;
  /** The run step, while a run the tab started waits for room in the sandbox. */
  pocAutoRunBusy: string;
  pocAutoRunHeld: string;
  /** Under the result's title: the test material it is of ({files}). */
  pocResultFrom: string;
  /** Where the result's values come from, when the PoC traced them. */
  pocSources: {
    /** {verified} of {total} citations were found in the source. */
    summary: string;
    show: string;
    hide: string;
    label: string;
    page: string;
    more: string;
    verdicts: { verified: string; check: string; reworded: string; unchecked: string };
  };
  pocGeneratedTitle: string;
  pocNotReadyTitle: string;
  pocDownload: string;
  pocNotGenerated: string;
  /** While the PoC tab is still asking whether a package exists. */
  pocLoading: string;
  /** Step titles of the PoC tab: package, test run, take into use. */
  pocStepPackage: string;
  pocStepRun: string;
  pocStepUse: string;
  pocSetupShow: string;
  pocSetupHide: string;
  pocPackageReady: string;
  pocPackageHasErrors: string;
  /** "{n} tiedostoa": the generated files, behind a disclosure. */
  pocFilesToggle: string;
  /** Under the deployment package's files: what only the working version carries, {names}. */
  pocWorkOnly: string;
  /** "Ajo käynnissä · {time}" while a sandbox run is going. */
  pocRunElapsed: string;
  pocRunSandboxHint: string;
  /** A step that opens only once the package exists. */
  pocNeedsPackage: string;
  pocUseReady: string;
  /** In place of pocUseReady when the run in view finished with warnings. */
  pocUseCheck: string;
  /** How to start the package's test page on one's own computer; the commands follow it. */
  pocTestPageHint: string;
  /** In its place for a package without the test page (app.py). */
  pocRunLocalReadme: string;
  /** Step 4's two ways to try the package: in the wizard, and on one's own computer. */
  pocTryHereTitle: string;
  pocRunLocalTitle: string;
  pocDownloadHint: string;
  /** "{n} riviä": length of the run log behind its disclosure. */
  pocLogLines: string;
  pocSuccess: string;
  pocFailed: string;
  pocLogStart: string;
  pocLogDeps: string;
  pocLogStep: string;
  pocLogStepOk: string;
  pocLogValidate: string;
  pocLogDone: string;
  pocLogGenerating: string;
  pocLogWrote: string;
  pocLogFailed: string;
  /**
   * An error whose cause stays in the server log. `{trace}` is the request's
   * trace id, which finds that log line; the message itself carries no detail.
   */
  errorGeneric: string;
  /** The api or the sandbox did not answer at all; `{trace}` as above. */
  errorUnreachable: string;
  /** The deployment has no usable sandbox; which piece is missing is in the log. */
  errorSandboxUnavailable: string;
  pocLogAgentPackage: string;
  pocInputsTitle: string;
  pocInputsNeededTitle: string;
  pocInputsReadTitle: string;
  /** What the checklist calls an input of each kind (the test page's own labels speak of its form). */
  pocInputKinds: { audio: string; document: string; text: string; table: string; data: string; file: string };
  pocInputSlotReady: string;
  pocInputSlotExampleOnly: string;
  pocInputSlotOptional: string;
  pocInputCreateSample: string;
  pocInputCreatingSample: string;
  pocInputAudioManualHint: string;
  pocInputsLoadError: string;
  pocInputsRetry: string;
  pocInputsEmpty: string;
  pocInputUpload: string;
  /** Primary upload label when the package still needs its first test file (#252). */
  pocInputUploadTest: string;
  pocInputUploading: string;
  pocInputRemove: string;
  pocInputExample: string;
  pocInputExampleHint: string;
  pocInputFailed: string;
  /** The PoC tab's upload refusals by status or code (lib/poc-input-readiness). */
  pocUploadNotFound: string;
  pocUploadNoPackage: string;
  pocUploadSampleNotSupported: string;
  /** An upload refused for one reason, from the api's `detail.reason`; `other` when it names none. */
  pocUploadRejected: Record<"name" | "empty" | "storage" | "unreadable" | "too_many" | "other", string>;
  /** The test input the run lacks, by the kind of file: {list} is its accepted extensions. */
  pocRunInputKind: Record<"audio" | "document" | "file", string>;
  /** {kind}: what the solution needs. */
  pocRunInputMissing: string;
  /** {kind} and {present}: what it needs, and the files there now. */
  pocRunInputMissingMore: string;
  /** The role of each package file the PoC tab opens first (lib/poc-input-readiness). */
  pocKeyFileRole: Record<"guide" | "entrypoint" | "config" | "prompt" | "schema", string>;
  /** Said of a file in the package tree that the editor opens read-only. */
  pocFileReadOnlyMark: string;
  pocOpenReadme: string;
  pocBrowseFiles: string;
  pocFrontendInclude: string;
  pocFrontendIncludeHint: string;
  /** After an image upload: what of the file's hidden text was removed, {parts}. */
  pocInputMetadataRemoved: string;
  pocDeployable: string;
  pocDeployableHint: string;
  /** In its place when a run has passed and the package was changed after it. */
  pocDeployableChanged: string;
  // ==== the PoC tab's file editor ====
  /** A file in the package's tree, as a button: {name}. */
  pocFileOpen: string;
  pocFileModeLabel: string;
  pocFileViewPreview: string;
  pocFileViewEdit: string;
  pocFileViewSource: string;
  pocFileLoading: string;
  /** What a screen reader calls the editor's text field: {name}. */
  pocFileEditorLabel: string;
  pocFileClose: string;
  pocFileSave: string;
  pocFileSaving: string;
  pocFileSaved: string;
  /** Puts the saved text back in the editor. */
  pocFileDiscard: string;
  /** Closing with unsaved text: the question and its two answers. */
  pocFileUnsaved: string;
  pocFileKeepEditing: string;
  pocFileDiscardClose: string;
  /** Why a file is shown but not edited. */
  pocFileReadOnly: string;
  pocFileTypeReadOnly: string;
  /** The package's code while the test runs use the shared runner key. */
  pocFileCodeNeedsOwnKey: string;
  /** Why a file cannot be opened. */
  pocFileNotText: string;
  pocFileTooLargeToOpen: string;
  pocFileNotFound: string;
  pocFileLoadFailed: string;
  /** A `.env` with keys is never read or kept by the server. */
  pocFileSecrets: string;
  /** Why a save was refused. */
  pocFileTooLargeToSave: string;
  pocFileConflict: string;
  pocFileConflictReload: string;
  pocFileWizardBusy: string;
  /** A key given a value in `.env.example`: {names} are the variables. */
  pocFileKeyValue: string;
  pocFileSaveFailed: string;
  /** What saving a file the test run is tied to (every file but a README) sets off: before Gate 3, and after it. */
  pocFileRetest: string;
  pocFileReopens: string;
  // ==== the .env form beside the deployable package ====
  pocEnvTitle: string;
  pocEnvNote: string;
  pocEnvOptional: string;
  /** A variable of the provider the package uses that it cannot run without. */
  pocEnvNeeded: string;
  /** The disclosure for every other provider's variables: {n}. */
  pocEnvRest: string;
  pocEnvShow: string;
  pocEnvHide: string;
  pocEnvAdd: string;
  pocEnvName: string;
  pocEnvValue: string;
  pocEnvRemove: string;
  pocEnvNameInvalid: string;
  pocEnvDownloadFailed: string;
  pocOpenCases: string;
  pocOpenCasesHint: string;
  pocCheckRunning: string;
  pocCheckFailed: string;
  pocCheckUnfinished: string;
  pocCheckAgain: string;
  pocResultTitle: string;
  pocResultNone: string;
  /** The grounding check passed. */
  pocResultChecksOk: string;
  /** The grounding check failed. */
  pocResultChecksBad: string;
  /** What to do, under the values the check names. */
  pocResultChecksThese: string;
  /** What to do when the check names no values. */
  pocResultChecksResult: string;
  /** The disclosure of a result value with no plain reading. */
  pocResultShowRaw: string;
  pocResultOpenCases: string;
  pocResultRecord: string;
  pocResultDocument: string;
  pocResultTranscript: string;
  pocResultFiles: string;
  pocResultSkipped: string;
  pocResultLog: string;
  approving: string;
  gate1ChecklistTitle: string;
  gate1Answered: string;
  /** A requirement point's status, read out beside its number or its tick. */
  pointAnswered: string;
  pointOpen: string;
  bcNotKnown: string;
  gateApprovedWake: string;
  noticeAgentBusy: string;
  noticeGateNotReady: string;
  noticeGateMoved: string;
  /** Gate 3 was refused: the package changed after the test run that passed. */
  noticePackageChanged: string;
  /** The button in that notice: opens the PoC tab at its run button. */
  noticePackageChangedAction: string;
  bcTitle: string;
  bcCurrentProcess: string;
  bcExpectedValue: string;
  bcKnowledgeProcesses: string;
  bcPainPoints: string;
  bcUsers: string;
  bcReviewers: string;
  bcDomain: string;
  /** Plain words for the knowledge processes the agent names by identifier. */
  bcKnowledgeProcessLabels: Record<string, string>;
  /** One plain line on what each knowledge process is, by identifier. */
  bcKnowledgeProcessHelp: Record<string, string>;
  /** A Gate 1 item whose value is one of a known few: choices in place of free text. */
  changeChoice: {
    /** Above the knowledge processes; several can hold together. */
    knowledgeLegend: string;
    /** The message's line for the chosen processes: {choice}. */
    knowledgeMessage: string;
    /** What the message calls each process, by identifier. */
    knowledgeSent: Record<string, string>;
    /** The free-text field under the processes. */
    knowledgeOther: string;
    /** An assumption holds or it does not. */
    assumptionLegend: string;
    holds: string;
    holdsMessage: string;
    holdsNot: string;
    holdsNotMessage: string;
  };
  /** Shown when the wizard has recorded nothing to review yet. */
  gate1ReviewEmpty: string;
  /** Above the fields for what Gate 1 still lacks (gate1Answer). */
  gate1MissingContext: string;
  asmTitle: string;
  asmIntro: string;
  /** What an assumption affects, after its text: {impact}. */
  asmImpact: string;
  /** Plain words for the impacts the agent names by identifier. */
  asmImpactLabels: Record<string, string>;
  asmUnconfirmed: string;
  asmConfirmed: string;
  gatheringCollecting: string;
  gatheringPrompt: string;
  solutionDoneTitle: string;
  /** Beside the download: what the package leaves out. */
  solutionDone: string;
  /** Before it, when the run the workspace shows finished with warnings. */
  solutionDoneWarnings: string;
  solutionDoneDownload: string;
  solutionDoneNoRun: string;
  /** Beside the download: the case view, where the solution is tried on own material. */
  solutionDoneTry: string;
  phasesTitle: string;
  saved: string;
  gateWaiting: string;
  skipToContent: string;
  sessionNameLabel: string;
  chatInputLabel: string;
  hideChat: string;
  /** Answer fields under a round of questions in the chat. */
  chatQuestions: {
    open: string;
    title: string;
    send: string;
    close: string;
    placeholder: string;
    placeholderOther: string;
    skipButton: string;
    skipped: string;
    skipHint: string;
    failed: string;
    intro: string;
    line: string;
    skip: string;
  };
  showChat: string;
  /** Accessible name of the handle that resizes the chat. */
  chatResize: string;
  /** Widen/narrow the docked chat on demand at wide desktop widths (#251). */
  chatWiden: string;
  chatNarrow: string;
  /** "Vaihe {n}/{total}": the step, where the timeline is not shown. */
  phaseOf: string;
  /** One line under each workspace tab name: what the tab shows. */
  wsTabHints: { flow: string; json: string; poc: string };
  /** Under the workspace tabs: the blueprint, diagram and package are AI output (AI Act art. 50). */
  wsAiMark: string;
  phaseProgressNav: string;
  streamFailed: string;
  chatThinking: string;
  /** In place of chatThinking while the wizard of the session is being started. */
  chatStarting: string;
  chatActivity: {
    write: string;
    writeFile: string;
    read: string;
    readFile: string;
    run: string;
    search: string;
    work: string;
    elapsed: string;
    steps: string;
    /** Plain words for the files the agent writes, by base name; others keep their name. */
    files: Record<string, string>;
    diagram: string;
    /** A diagram's accessible name with its steps in order: {steps}. */
    diagramSteps: string;
    diagramDrawing: string;
    diagramExpand: string;
    diagramClose: string;
    /** The card behind a GAIK component's name in a reply. */
    components: {
      /** What the component does, from the registry: {inputs}, {outputs}. */
      line: string;
      docs: string;
      /** Plain words for the registry's artifact types; others are shown as text. */
      artifacts: Record<string, string>;
    };
    /** The chat panel's own words. The page hands the chat this group, so they live here. */
    panel: {
      /** In the message field while a gate's chip is attached: {n}. */
      gatePlaceholder: string;
      referenceRemove: string;
      /** In place of the send button while a reply is being written. */
      stop: string;
      /** The same button once it is pressed, until the reply has ended. */
      stopping: string;
      /** Under a reply the user stopped. */
      stopped: string;
      background: string;
      nonTechnical: string;
      nonTechnicalText: string;
      technical: string;
      technicalText: string;
      nonTechnicalHint: string;
      technicalHint: string;
      pace: string;
      quick: string;
      quickText: string;
      thorough: string;
      thoroughText: string;
      quickHint: string;
      thoroughHint: string;
      /** The empty chat while it is the page (lib/session-start): the question,
       *  what the wizard does with the answer, what to write, and examples. */
      start: {
        title: string;
        lede: string;
        placeholder: string;
        examples: string;
        exampleList: { title: string; prompt: string }[];
      };
      /** A gate approved in the panel, as an event line in the chat: {n}. */
      gateApproved: string;
      /** The language button the wizard offers; the same in both dictionaries. */
      languageOffer: Record<"fi" | "en", { label: string; message: string }>;
    };
  };
  chatBusy: string;
  chatErrors: {
    tooLong: string;
    capacity: string;
    agentBusy: string;
    rateLimited: string;
    turnLimit: string;
    /** A usage cap is reached (402 usage_cap): this session's, the account's or the month's. */
    usageSession: string;
    usageUser: string;
    usageDeployment: string;
  };

  phases: string[];
  gates: { locked: string; pending: string; approved: string; rejected: string };

  // login page notices, chosen by code (app/login/notices.ts)
  loginErrors: Record<LoginErrorCode, string>;
  loginMessages: Record<LoginMessageCode, string>;
};

const fi: Dict = {
  locale: "fi",
  appName: "GAIK Solution Wizard",
  signOut: "Kirjaudu ulos",

  // ==== lane:shell ====
  nowSteps: [
    "Kuvaa chatissa nykyinen prosessi, käytettävä aineisto ja tulos, jonka haluat.",
    "Vastaa wizardin kysymyksiin chatissa. Kohdan, jota et tiedä, voit ohittaa.",
    "Tarkista chatissa wizardin kokoama määrittely ja alla poimittavat kentät. Kerro, jos jotain puuttuu.",
    "Tarkista kerätyt vaatimukset ja avoimet oletukset.",
    "Wizard ehdottaa chatissa poimittavat kentät. Vahvista ne tai kerro, mitä lisätään, poistetaan tai nimetään toisin.",
    "Wizard valitsee kullekin vaiheelle komponentin ja perustelee valinnan chatissa. Kysy, jos jokin mietityttää.",
    "Wizard kokoaa ratkaisun rakenteen ja kysyy chatissa rooleista ja poikkeuksista. Rakennetta voi muokata myös {json}-välilehdellä.",
    "Tarkista {flow}-välilehdellä vaiheet, roolit ja poikkeuspolut. Pyydä muutokset chatissa.",
    "Tarkista työnkulku ja blueprint.",
    "Testiajo käynnistyy {poc}-välilehdellä, kun paketti on valmis. Voit lisätä oman testiaineiston ja ajaa testin uudelleen.",
    "Tarkista testiajon tulos {poc}-välilehdellä. Kerro chatissa, jos jotain pitää muuttaa.",
    "Wizard päivittää dokumentaation ja kertoo chatissa, mitä paketissa on.",
    "Lataa käyttöönottopaketti {poc}-välilehdeltä ja tarkista sen dokumentaatio.",
  ],
  nowGate3Run: "Testi onnistui. Tarkista tulos {poc}-välilehdellä ja valitse sitten {approve} tai {request}.",
  nowGate3Changed: "PoC-paketti muuttui onnistuneen testiajon jälkeen. Aja testi uudelleen {poc}-välilehdellä, niin testiajon voi hyväksyä.",
  nowDone: "Kaikki gatet on hyväksytty. Lataa käyttöönottopaketti tai kokeile ratkaisua omilla tapauksillasi.",
  nowDoneNoRun: "Kaikki gatet on hyväksytty. Aja vielä testi {poc}-välilehdellä, niin käyttöönottopaketin voi ladata.",
  nowGateApproved: "Gate {n} on jo hyväksytty. Jatka seuraavaan vaiheeseen.",
  gateTopics: ["Vaatimukset", "Ratkaisun rakenne", "Testiajo", "Luovutus"],
  gateDecisions: [
    "Hyväksy vaatimukset",
    "Hyväksy ratkaisun rakenne",
    "Hyväksy testiajo",
    "Hyväksy luovutus",
  ],
  gateApproveShort: "Hyväksy",
  gateApproveNotes: [
    "Hyväksynnän jälkeen wizard suunnittelee ratkaisun näiden vaatimusten pohjalta.",
    "Hyväksynnän jälkeen wizard rakentaa tästä rakenteesta PoC-paketin.",
    "Hyväksynnän jälkeen wizard viimeistelee dokumentaation ja käyttöönottopaketin.",
    "Hyväksyntä päättää työn, ja käyttöönottopaketin voi ladata.",
  ],
  gateChecks: [
    [
      "Liiketoimintakonteksti: nykyprosessi ja odotettu arvo",
      "Kerätyt vaatimukset ja määrittely",
      "Avoimet oletukset",
    ],
    [
      "Komponentit vaiheittain",
      "Blueprint: vaiheet, syötteet ja tulokset",
      "Työnkulkukaavio ja roolit",
    ],
    [
      "PoC-paketti",
      "Onnistunut testiajo esimerkkiaineistolla",
      "Tuloksen kentät vastaavat odotettua",
    ],
    ["Dokumentaatio", "Käyttöönottopaketti"],
  ],
  gateChecksTitle: "Hyväksynnässä tarkistat:",
  gateChip: "Gate {n} · {topic}",
  gateRequestChanges: "Pyydä muutoksia",
  gateRequestPrefix: "Muutospyyntö ennen Gate {n}:n ({topic}) hyväksyntää:",
  gateChange: "Muuta",
  gateChangeLabel: "Muuta hyväksyttyä vaihetta: {topic}",
  gateChangePrefix: "Haluan muuttaa hyväksyttyä vaihetta Gate {n} ({topic}):",
  gateReopen: {
    question:
      "Avataanko Gate {n} uudelleen? Hyväksyt sen muutoksen jälkeen uudelleen, samoin sitä seuraavat gatet.",
    confirm: "Avaa uudelleen",
    cancel: "Peruuta",
    working: "Avataan…",
    busy: "Wizard vastaa vielä. Odota vastausta ja yritä sitten uudelleen.",
    failed: "Gatea ei voitu avata. Yritä uudelleen.",
  },
  gateReopenedByUser:
    "Gate {n} ({topic}) on avattu uudelleen muutosta varten. Kerro chatissa, mitä muutetaan, ja hyväksy gate, kun muutos on tehty. Hyväksyt sen jälkeen uudelleen myös sitä seuraavat gatet.",
  gateReopenedByWizard:
    "Wizard avasi Gate {n}:n ({topic}) uudelleen pyytämääsi muutosta varten. Tarkista muutos ja hyväksy gate. Hyväksyt sen jälkeen uudelleen myös sitä seuraavat gatet.",
  gateReopenedByChange:
    "Gate {n} ({topic}) avattiin uudelleen, koska sen hyväksymä sisältö muuttui chatissa pyytämäsi muutoksen myötä. Tarkista muutos ja hyväksy gate. Hyväksyt sen jälkeen uudelleen myös sitä seuraavat gatet.",
  gateRejected: "Tämä gate on hylätty. Pyydä muutoksia tai hyväksy, kun korjaukset on tehty.",
  gateStaleResult: "Tulos on aiemmasta paketista. Hyväksy, kun nykyisen paketin ajo on onnistunut.",
  gateShowMe: "Näytä sivulla",
  gateShowMeName: "Näytä hyväksyntä sivulla",
  gatePanelDismiss: "Piilota hyväksyntäpaneeli",
  gatePanelShow: "Näytä toiminnot",
  gatePanelWaiting: "{topic} odottaa hyväksyntää",
  gate1Answer: {
    notKnown: "Ei tiedossa",
    notKnownItem: "Ei tiedossa: {item}",
    send: "Lähetä wizardille",
    working: "Wizard kirjaa vastauksia…",
    failed: "Vastaukset eivät lähteneet wizardille. Yritä uudelleen.",
    messageIntro: "Täydennän Gate 1:n puuttuvat tiedot:",
    messageAnswer: "- {item}: {answer}",
    messageNotKnown:
      "- {item}: en tiedä. Kirjaa kohtaan paras arviosi keskustelun perusteella ja lisää se avoimeksi oletukseksi, jotta Gate 1 voidaan hyväksyä.",
  },
  changeHere: {
    change: "Muuta",
    item: "Muuta: {item}",
    field: "Mikä on oikein?",
    send: "Lähetä wizardille",
    cancel: "Peruuta",
    working: "Wizard käsittelee muutosta…",
    failed: "Muutos ei lähtenyt wizardille. Yritä uudelleen.",
  },
  asmChip: "Oletus {n}",
  asmPrefix: "Koskee oletusta {n}, lainattuna: \"{text}\"",
  bcPrefix: "Koskee liiketoimintakontekstin kohtaa {field}, lainattuna: \"{text}\"",
  // ==== end lane:shell ====

  // ==== lane:tabs ====
  wsTabNow: "Nyt",
  wsTabLocked: "lukittu",
  planEdit: "Muokkaa kaaviota",
  planEditBlueprint: "Muokkaa blueprintia",
  blueprintEditCost: "Testattava paketti tehdään tästä blueprintista: muutos vaatii uuden paketin ja testiajon.",
  planPreparing: "Wizard valmistelee ratkaisun rakennetta. Se näkyy tässä, kun se on valmis.",
  planPreparingSteps: "Wizard valmistelee ratkaisun vaiheita. Ne näkyvät tässä, kun ne ovat valmiit.",
  wsFormDragOnly: "Järjestystä voi muuttaa, kun vaiheita on vähintään kaksi",
  bcAdd: "Lisää",
  bcAddItem: "Lisää: {item}",
  bcAddField: "Mitä kohtaan kirjataan?",
  bcAddPrefix: "Koskee liiketoimintakontekstin kohtaa {field}, jota ei ole vielä kirjattu.",
  planDone: "Valmis",
  planAskInChat: "Muuta chatissa",
  planStepRefLabel: "Vaihe {n} · {name}",
  planStepRefPrefix: 'Koskee prosessin vaihetta {n} (id {id}), lainattuna: "{name}"',
  planDetails: "Komponentti ja asetukset",
  pocLocked: "Avautuu, kun Gate 2 on hyväksytty",
  pocPackageDetails: "Paketin tiedot",
  pocRegenConfirm: "Uusi paketti korvaa nykyisen.",
  pocRegenReplace: "Korvaa paketti",
  pocCancel: "Peruuta",
  pocResultEmpty: "Tulos näkyy tässä testiajon jälkeen.",
  pocResultYes: "Kyllä",
  pocResultNo: "Ei",
  pocResultEmptyList: "Ei yhtään",
  pocResultPercent: "{n} %",
  pocResultNeedsReview: "Tarkistettava",
  pocResultShow: "Näytä",
  pocResultHide: "Piilota",
  pocResultDownloadFile: "Lataa {name}",
  // ==== end lane:tabs ====

  // ==== lane:editors ====
  bpmnFitView: "Sovita näkymään",
  flowFullView: "Suurenna kaavio",
  flowFullViewExit: "Pienennä kaavio",
  bpmnMinimap: "Kaavion pienoiskartta",
  bpmnShowData: "Näytä data",
  bpmnResetLayout: "Palauta asettelu",
  bpmnResetLayoutTitle: "Palautetaanko kaavion asettelu?",
  bpmnResetLayoutBody:
    "Siirtämäsi vaiheet ja viivat palaavat paikkoihin, joihin kaavio ne alun perin piirsi. Vaiheet ja niiden sisältö eivät muutu. Palautus koskee sekä datalla että ilman dataa piirrettyä kaaviota.",
  bpmnResetLayoutConfirm: "Palauta asettelu",
  bpmnResetLayoutDone: "Asettelu palautettu.",
  bpmnPaletteAddTask: "Lisää vaihe prosessin loppuun",
  bpmnPaletteConnect: "Yhdistä vaiheet: vedä vaiheesta toiseen",
  bpmnPadRename: "Nimeä uudelleen",
  bpmnPadDelete: "Poista",
  bpmnPadAppend: "Lisää vaihe tämän jälkeen",
  bpmnPadMoveEarlier: "Siirrä aiemmaksi",
  bpmnPadMoveLater: "Siirrä myöhemmäksi",
  bpmnMoveBlockedByData: "Ei voi siirtää: \"{user}\" käyttää dataa, jonka \"{maker}\" tuottaa.",
  bpmnPadConnect: "Yhdistä toiseen vaiheeseen",
  bpmnDerivedElement:
    "Tämä osa piirretään blueprintin muista tiedoista, joten sitä ei muokata kaaviossa. Pyydä muutosta wizardilta.",
  bpmnNeedsWizardApi: "Vain luku: kaavion muokkaus tarvitsee wizardin palvelun, joka ei ole nyt käytössä.",
  bpmnNeedsDraft:
    "Vain luku: kaaviota voi muokata, kun wizard on kirjoittanut ensimmäisen blueprintin. Sitä ennen muutokset tehdään yksinkertaisessa kaaviossa.",
  bpmnCannotUndo: "Viimeisintä muutosta ei voi kumota.",
  bpmnTooLarge: "Muutos on liian suuri tallennettavaksi.",
  opRefusalUnsupportedEdit: "Ei tallennettu: tätä muutosta ei voi tehdä täällä. Pyydä sitä wizardilta chatissa.",
  opRefusalNotFound: "Muutosta ei tehty: kohdetta ei löydy. Blueprint on voinut muuttua, joten lataa näkymä uudelleen.",
  opRefusalLastStep: "Vaihetta ei poistettu: työnkulussa on oltava vähintään yksi vaihe.",
  opRefusalUnknownStep: "Muutosta ei tehty: valittua vaihetta ei ole.",
  bpmnRenameStepGone: "Nimeä ”{name}” ei tallennettu: vaihe poistettiin muualla.",
  bpmnEditStepGone: "Vaiheen muutosta ei tallennettu: vaihe poistettiin muualla.",
  bpmnTypeStepIsDecision: "Vaiheen ”{name}” tyyppiä ei vaihdettu: se on muualla tehdyn muutoksen jälkeen päätös.",
  bpmnPadChangeType: "Vaihda vaiheen tyyppi",
  bpmnStepDescription: "Kuvaus",
  bpmnStepDescriptionCount: "{n} / {max} merkkiä",
  bpmnStepSaveHint: "Enter tai kentästä poistuminen tallentaa, Esc peruu.",
  bpmnStepNeedsComponent: "Tekoälyvaihe tarvitsee komponentin: pyydä wizardia valitsemaan se.",
  bpmnPaletteAddLane: "Lisää kaista",
  bpmnNewLaneName: "Uusi kaista",
  bpmnPadRenameLane: "Nimeä kaista uudelleen",
  bpmnPadRemoveLane: "Poista kaista",
  bpmnLaneInUse: "Kaistaa ei poistettu: siinä on vaiheita. Siirrä ne ensin toiseen kaistaan.",
  bpmnPadAddDecision: "Lisää päätös tämän jälkeen",
  bpmnPadEditDecision: "Muokkaa päätöstä",
  bpmnPadRemoveDecision: "Poista päätös",
  bpmnDecisionAddTitle: "Lisää päätös",
  bpmnDecisionEditTitle: "Muokkaa päätöstä",
  bpmnDecisionHelp:
    "Päätös jakaa prosessin haaroihin. Anna kullekin haaralle ehto ja vaihe, johon se johtaa. Haaroja on {min}–{max}.",
  bpmnDecisionName: "Päätöksen nimi",
  bpmnDecisionBranch: "Haara {n}",
  bpmnDecisionCondition: "Ehto",
  bpmnDecisionTarget: "Johtaa vaiheeseen",
  bpmnDecisionEnd: "Päätä käsittely",
  bpmnDecisionStopNote: "Päättää koko käsittelyn heti, myös rinnakkaiset haarat. Myöhempiä raportti- tai vientivaiheita ei suoriteta.",
  bpmnDecisionEndReportDelivery: "Valmis: raportti ja vienti",
  bpmnDecisionEndReport: "Valmis: raportti",
  bpmnDecisionEndDelivery: "Valmis: vienti",
  bpmnDecisionEndNoteReportDelivery:
    "Valmis kulkee raportin ja viennin kautta. Jos käsittely päättyy ilman tulosta, lisää hylkäyspolku.",
  bpmnDecisionEndNoteReport: "Valmis kulkee raportin kautta. Jos käsittely päättyy ilman tulosta, lisää hylkäyspolku.",
  bpmnDecisionEndNoteDelivery: "Valmis kulkee viennin kautta. Jos käsittely päättyy ilman tulosta, lisää hylkäyspolku.",
  bpmnDecisionEndNoteSuccess: "Valmis päättää käsittelyn onnistuneesti. Jos käsittely päättyy ilman tulosta, lisää hylkäyspolku.",
  bpmnDecisionEndReportComplete: "Raportti on jo valmis tässä kohdassa.",
  bpmnDecisionEndReportConditional: "Jos haara ohittaa raporttivaiheen, raportti voidaan lisätä loppuun.",
  bpmnDecisionEndDeliveryComplete: "Työnkulun omat vientivaiheet on jo tehty tässä kohdassa.",
  bpmnDecisionEndDeliveryConditional: "Jos haara ohittaa vientivaiheen, vienti voidaan lisätä loppuun.",
  bpmnDecisionAddBranch: "Lisää haara",
  bpmnDecisionRemoveBranch: "Poista haara {n}",
  bpmnDecisionSameTarget: "Kaikki haarat johtavat samaan paikkaan: valitse ainakin yhdelle toinen vaihe.",
  bpmnDecisionSave: "Tallenna päätös",
  bpmnDecisionCancel: "Peruuta",
  bpmnLoopRefused:
    "Muutosta ei tehty: prosessi palaisi sen jälkeen aiempaan vaiheeseen. Haara ei voi johtaa taaksepäin; lisää vaiheelle korjauspolku.",
  bpmnPadAddRework: "Lisää korjauspolku",
  bpmnPadEditRework: "Muokkaa polkua",
  bpmnPadRemoveRework: "Poista polku",
  bpmnReworkAddTitle: "Lisää korjauspolku",
  bpmnReworkEditTitle: "Muokkaa polkua",
  bpmnReworkHelp:
    "Kun ehto täyttyy, työ palaa korjattavaksi tähän tai aiempaan vaiheeseen, tai prosessi päättyy (hylkäys).",
  bpmnReworkName: "Polun nimi",
  bpmnReworkCondition: "Ehto",
  bpmnReworkOutcome: "Mitä sitten",
  bpmnReworkBackTo: "Takaisin vaiheeseen: {step}",
  bpmnReworkEnd: "Prosessi päättyy",
  bpmnReworkSave: "Tallenna polku",
  bpmnPadRenameDataObject: "Nimeä dataobjekti uudelleen",
  bpmnPadConnectData: "Yhdistä vaiheeseen: vaihe käyttää dataobjektia",
  bpmnDataSecondProducer:
    "Muutosta ei tehty: toinen vaihe tuottaa jo tämän dataobjektin. Dataobjektin tuottaa yksi vaihe.",
  bpmnDataStillUsed:
    "Yhteyttä ei poistettu: vaihe on ainoa, joka tuottaa tämän dataobjektin, ja toinen vaihe käyttää sitä. Poista ensin se käyttö.",
  bpmnDataAlreadyLinked: "Muutosta ei tehty: vaihe on jo yhdistetty tähän dataobjektiin.",
  bpmnDataOnlyProducer:
    "Yhteyttä ei poistettu: vaihe on ainoa, joka tuottaa tämän dataobjektin, joten yhteys pysyy.",
  bpmnStepLane: "Kaista (kuka tekee)",
  bpmnStepLaneDefault: "Tyypin oletuskaista",
  bpmnUndo: "Kumoa",
  bpmnUndone: "Viimeisin muutos kumottu.",
  bpmnNothingToUndo: "Ei kumottavaa.",
  bpmnAgentBusy: "Wizard vastaa juuri. Tee muutos uudelleen, kun vastaus on valmis.",
  bpmnOpRefusedField: "Muutosta ei tehty: tarkista {field}.",
  bpmnOpRefused: "Muutosta ei voitu tehdä.",
  bpmnDataOrderRefused: "Muutosta ei tehty: vaiheen on tultava sen vaiheen jälkeen, joka tuottaa sen käyttämän datan.",
  bpmnConnectRefused:
    "Vain vaiheita voi yhdistää. Blueprintista piirretyt laatikot, päätökset sekä alku ja loppu yhdistetään automaattisesti.",
  bpmnConnectRefusedData: "Data-objektin voi yhdistää vain tehtävävaiheeseen, ei päätökseen.",
  bpmnDerivedFlow: "Tämä nuoli piirretään blueprintista, eikä sitä voi poistaa kaaviossa. Pyydä muutosta wizardilta.",
  bpmnDerivedPdf: "Piirretty, koska ratkaisun tuotos sisältää PDF-raportin. Pyydä muutosta wizardilta.",
  bpmnDerivedSend: "Piirretty, koska ratkaisu lähettää tuloksensa toiseen järjestelmään. Pyydä muutosta wizardilta.",
  bpmnDerivedApproval:
    "Ihmisen tarkistuksen jälkeinen päätös, piirretty tarkistusvaiheesta. Muuta tarkistusvaihetta tai pyydä muutosta wizardilta.",
  bpmnDerivedChatPrefix: "Koskee kaavion osaa {name}, joka piirretään blueprintista: ",
  bpmnEditHelp: "Jokainen muutos tallentuu heti. Kumoa peruu viimeisimmän.",
  blueprintFieldNames: {
    step_id: "vaihe",
    name: "vaiheen nimi",
    after: "edeltävä vaihe",
    before: "seuraava vaihe",
    source: "vaihe, josta nuoli lähtee",
    target: "vaihe, johon nuoli päättyy",
    type: "vaiheen tyyppi",
    description: "vaiheen kuvaus",
    lane_id: "kaista",
    decision_id: "päätös",
    branches: "päätöksen haarat",
    condition: "haaran ehto",
    attached_to: "vaihe, jolla polku on",
    outcome: "polun jatko",
    exception_id: "polku",
    artifact_id: "dataobjekti",
    label: "dataobjektin nimi",
    role: "dataobjektin käyttö",
  },
  bpmnSaved: "Tallennettu. Wizard näkee muutoksen seuraavasta chat-viestistäsi.",
  bpmnStepTitle: "Vaihe {n}",
  editorRetry: "Yritä uudelleen",
  flowViewLabel: "Näkymä",
  flowViewDiagram: "Kaavio",
  flowViewList: "Lista",
  stepChatAsk: "Pyydä wizardia muuttamaan vaihetta {name}",
  stepChatButton: "Muuta chatissa",
  stepChatShort: "Muuta",
  stepChatLabel: "Vaihe {n} · {name}",
  stepChatPrefix: 'Koskee prosessin vaihetta {n} (id {id}), lainattuna: "{name}"',
  formUnsavedStepName: "Ei tallennettu: anna vaiheelle nimi",
  formUnsavedName: "Ei tallennettu: anna blueprintille nimi",
  formStepDeleted: "Vaihe poistettu",
  formUndo: "Kumoa",
  formTechDetails: "Tekniset asetukset",
  formKeepMine: "Tallenna omat muutokseni",
  formTakeNewer: "Ota uudempi versio",
  formDoneUnsaved: "Lomake pysyy auki, koska muutoksia ei ole voitu tallentaa.",
  formMoveStepUp: "Siirrä vaihe ylemmäs",
  formMoveStepDown: "Siirrä vaihe alemmas",
  // ==== end lane:editors ====

  // ==== workflow flow view ====
  flowViewBpmn: "Avaa BPMN-kaaviona",
  flowCanvasLabel: "Työnkulku kaaviona: vaiheet järjestyksessä",
  flowAskWizard: "Pyydä wizardia muuttamaan tätä vaihetta",
  flowAddStepAfter: "Lisää vaihe tämän jälkeen",
  flowAddReviewAfter: "Lisää ihmisen tarkistus tämän jälkeen",
  flowNewStepName: "Uusi vaihe",
  flowOutcomeApproved: "Hyväksyy",
  flowOutcomeNext: "Hyväksyy: jatkuu vaiheeseen {n}",
  flowSaveNote: "Blueprint päivitetty Työnkulku-välilehden kaaviosta",
  flowOutcomeDone: "Hyväksyy: valmis",
  flowOutcomeEnds: "Hylkää: käsittely päättyy",
  flowOutcomeReturns: "Hylkää: palaa vaiheeseen {n}",
  flowLocked: "Vain luku: muutos vaatii uuden paketin ja testiajon. Valitse vaihe ja pyydä muutosta wizardilta.",
  flowEditDone: "Lopeta muokkaus",
  flowEditDoneWaits: "Tallenna tai hylkää muutokset ensin.",
  flowEditHelp: "Jokainen muutos tallentuu heti, ja wizard näkee sen seuraavasta chat-viestistäsi.",
  flowChangedElsewhere: "Blueprint muuttui muualla, joten muutostasi ei tallennettu. Kaaviossa on nyt uusi versio.",
  flowUpdatedFromChat: "Päivitetty chatista",
  flowUpdatedElsewhere: "Päivitetty uusimpaan versioon",
  flowBlueprintVersion: "blueprintin versio {n}",
  // ==== end workflow flow view ====

  // ==== lane:chat ====
  gatheringAsk: "Vastaa chatissa",
  gatheringAskChip: "Kohta {n} · {question}",
  gatheringAskPrefix: "Vastaus tarkistuslistan kohtaan {n}, lainattuna: \"{question}\"",
  // ==== end lane:chat ====

  loginSubtitle: "Kirjaudu jatkaaksesi",
  loginAiNotice:
    "Wizard on tekoälyavustaja: sen vastaukset ja tuottamat luonnokset ovat tekoälyn tuottamia.",
  devHintPre: "Dev-tila päällä. Kirjaudu tunnuksilla",
  devHintPost: "(esitäytetty alle).",
  email: "Sähköposti",
  password: "Salasana",
  login: "Kirjaudu",

  privacyLink: "Tietosuojaseloste",
  helpLink: "Ohje",
  gaikDemosLink: "GAIK-demot",
  signUpInDemo: "Ei tunnusta? Luo se GAIK-demossa",
  pocInputReminder:
    "Käytä synteettistä tai anonymisoitua aineistoa. Älä lataa henkilötietoja, ellei se ole tarpeen.",
  exportSessionOpen: "Lataa session tiedot ZIP-tiedostona",
  searchSessions: "Hae sessioita",
  searchSessionsPlaceholder: "Hae nimellä",
  noSearchResults: "Ei sessioita haulla \"{q}\".",
  clearSearch: "Näytä kaikki",
  dayToday: "Tänään",
  dayYesterday: "Eilen",
  dayThisWeek: "Viimeiset 7 päivää",
  dayEarlier: "Aiemmin",
  deleteSessionOpen: "Poista",
  deleteSessionTitle: "Poista sessio pysyvästi",
  deleteSessionBody:
    "Sessio, sen keskustelu, blueprintit, ladatut tiedostot ja ajojen tulokset poistetaan. Tätä ei voi perua.",
  deleteSessionConfirmLabel: "Vahvista kirjoittamalla session nimi",
  deleteSessionConfirm: "Poista pysyvästi",
  deleteSessionCancel: "Peruuta",
  deleteSessionMismatch: "Nimi ei täsmää.",
  deleteSessionBusy: "Wizard vastaa vielä. Yritä hetken päästä uudelleen.",
  deleteSessionProtected: "Tätä sessiota ei voi poistaa, koska ylläpito säilyttää sen.",
  deleteSessionFailed: "Poisto ei onnistunut. Yritä uudelleen.",
  sidebarLabel: "Sivupalkki",
  sessionsNav: "Sessiot",
  newSession: "Uusi sessio",
  sidebarCollapse: "Pienennä sivupalkki",
  sidebarExpand: "Avaa sivupalkki",
  sidebarClose: "Sulje sivupalkki",
  sessionActions: "Toiminnot: {title}",
  renameSession: "Nimeä uudelleen",
  renameFailed: "Nimen tallennus ei onnistunut.",
  exportSessionShort: "Lataa ZIP",
  noSessions: "Ei vielä sessioita.",
  sessionsLoadFailed: "Sessioita ei saatu haettua.",
  accountLabel: "Käyttäjä",
  languageLabel: "Kieli",
  startFailed: "Session aloitus ei onnistunut. Yritä uudelleen.",
  sessionLimit:
    "Tunnuksellasi on jo niin monta keskeneräistä sessiota kuin se sallii. Vie yksi loppuun (hyväksy sen viimeinen gate) tai poista sessio, jota et enää tarvitse.",
  recordingChoice: {
    title: "Saako tämän session tiedot ja viestit tallentaa?",
    body: "Jos sallit, tallennetaan wizardin seurantaa ja kehittämistä varten kestot, token-määrät, kustannukset ja vaiheiden tilat sekä viestiesi ja wizardin vastausten teksti. Palvelun yleiset mittarit ja virhelokit kerätään kaikista sessioista ilman sessiotunnusta. Vastausta ei voi muuttaa myöhemmin.",
    allow: "Saa tallentaa",
    decline: "Älä tallenna",
    failed: "Vastauksen tallennus ei onnistunut. Yritä uudelleen.",
    waiting: "Vastaa ensin yllä olevaan kysymykseen",
    inForceStored: "Tähän sessioon on jo vastattu: käyttötiedot tallennetaan, viestien tekstiä ei. Vastausta ei voi muuttaa.",
    inForceStoredText: "Tähän sessioon on jo vastattu: tiedot ja viestien teksti tallennetaan. Vastausta ei voi muuttaa.",
    inForceStoredUnknown: "Tähän sessioon on jo vastattu: tallennus on sallittu. Vastausta ei voi muuttaa.",
    inForceNotStored: "Tähän sessioon on jo vastattu: tietoja ja viestejä ei tallenneta. Vastausta ei voi muuttaa.",
  },
  sessionNotFound: "Sessiota ei löytynyt.",
  done: "Valmis",
  step: "Vaihe",
  untitledSession: "Nimetön sessio",
  updated: "Päivitetty",

  chat: "Keskustelu",
  chatPlaceholder:
    "Chat-paneeli (placeholder). Tähän tulevat vaatimuskeruu ja gate-hyväksynnät.",
  chatGreeting:
    "Hei! Olen tekoälyavustaja. Kerro liiketoimintaongelmasta, niin autan muotoilemaan siitä GenAI-käyttötapauksen.",
  chatAiNotice: "Vastaukset tuottaa tekoäly. Tarkista ne ennen käyttöä.",
  chatAssistantLabel: "Tekoälyavustaja",
  chatInputPlaceholder: "Kirjoita viesti…",
  chatSend: "Lähetä",
  chatMockReplyPre: "Kiitos viestistä. Kirjasin sen vaiheeseen ",
  chatMockReplyPost:
    ". (Mock-vastaus — varsinainen agentti kytketään myöhemmin.)",
  workspace: "Työtila",
  activeBlueprint: "Aktiivinen blueprint",
  phaseUpper: "VAIHE",
  workspacePlaceholder:
    "BPMN-canvas / JSON-blueprint / PoC / dokumentaatio (placeholder). Tämän vaiheen sisältö renderöityy tähän.",
  wsTabFlow: "Työnkulku",
  wsTabJson: "Blueprint",
  wsTabPoc: "PoC",
  wsBlueprintGoal: "Tavoite",
  wsStepAi: "Tekoäly",
  wsStepHuman: "Ihmisen tarkistus",
  wsStepIo: "Syöte tai tulos",
  wsBpmnLoading: "Ladataan kaaviota…",
  wsBpmnError: "Kaaviota ei saatu ladattua.",
  wsStepList: "Prosessin vaiheet",
  wsBpmnSaving: "Tallennetaan…",
  wsBpmnSaveError: "Tallennus epäonnistui",
  wsBpmnSaved: "Tallennettu",
  wsBpmnZoomIn: "Lähennä",
  wsBpmnZoomOut: "Loitonna",
  wsBpmnToolbar: "Näkymä ja zoomaus",
  wsBpmnPropertiesName: "Nimi",
  wsBpmnPropertiesType: "Tyyppi",
  wsBpmnPropertiesClose: "Sulje",
  wsBpmnTypeNames: {
    "bpmn:Task": "Tehtävä",
    "bpmn:UserTask": "Ihmisen tehtävä",
    "bpmn:ServiceTask": "Järjestelmän tehtävä",
    "bpmn:ScriptTask": "Automaattinen tehtävä",
    "bpmn:SendTask": "Lähetystehtävä",
    "bpmn:ManualTask": "Käsin tehtävä työ",
    "bpmn:CallActivity": "Aliprosessi",
    "bpmn:ExclusiveGateway": "Valinta",
    "bpmn:ParallelGateway": "Rinnakkaiset haarat",
    "bpmn:InclusiveGateway": "Aktiivisten haarojen yhdistäminen",
    "bpmn:StartEvent": "Alku",
    "bpmn:EndEvent": "Loppu",
    "bpmn:IntermediateThrowEvent": "Välitapahtuma",
    "bpmn:DataObjectReference": "Dataobjekti",
    "bpmn:DataStoreReference": "Tietovarasto",
    "bpmn:SequenceFlow": "Siirtymä",
    "bpmn:Lane": "Rooli",
    "bpmn:Participant": "Prosessi",
  },
  wsSavedPocNote: "Blueprint päivitettiin, mutta PoC-paketti ei päivity itsestään.",
  wsJsonSaving: "Tallennetaan…",
  wsJsonSaveError: "Tallennus epäonnistui",
  wsJsonSaved: "Tallennettu",
  wsJsonInvalid: "Ei tallennettu: JSON ei ole kelvollinen",
  wsJsonChangedElsewhere: "Blueprint muuttui muualla, kun muutoksesi olivat vielä tallentamatta.",
  wsJsonInvalidDraft: "Ei tallennettu: blueprint ei ole kelvollinen kohdassa {field}.",
  wsJsonReadonlySection: "Ei tallennettu: osiota {field} ylläpitää wizard, eikä sitä voi muokata täällä.",
  bpViewLabel: "Blueprintin näkymä",
  bpViewSteps: "Työnkulun vaiheet",
  bpViewFull: "Koko blueprint",
  fullBpLoading: "Ladataan blueprintia…",
  fullBpNeedsApi: "Koko blueprint näkyy, kun wizardin palvelin on käytössä. Tässä tilassa sitä ei ole.",
  fullBpNoDraft: "Blueprintia ei ole vielä. Se näkyy täällä, kun wizard on kirjoittanut sen.",
  fullBpLoadError: "Blueprintia ei saatu ladattua.",
  fullBpDownload: "Lataa JSON",
  fullBpAdvanced: "Edistynyt: muokkaa JSONia",
  fullBpEditorLabel: "Blueprint JSON-muodossa",
  fullBpReadonly: "vain luku",
  fullBpEditHelp: "Varjostettuja osioita ylläpitää wizard, eikä niitä voi muokata. Muutos tallentuu, kun painat Tallenna.",
  fullBpLockedEdit: "Tämä osio on vain luettavissa. Sitä muutetaan chatissa tai lomakkeella.",
  fullBpSave: "Tallenna",
  fullBpCancel: "Peruuta",
  fullBpParseError: "Ei tallennettu: JSON ei ole kelvollinen rivillä {line}, sarakkeessa {column}.",
  fullBpNotObject: "Ei tallennettu: blueprintin pitää olla JSON-olio ({ … }).",
  fullBpRefused: "Ei tallennettu: {field}: {message}",
  fullBpChangedElsewhere: "Blueprint muuttui muualla, eikä muutostasi tallennettu. Tekstisi on yhä editorissa.",
  fullBpReload: "Lataa uudempi versio (hylkää muutokseni)",
  fullBpKeepEditing: "Jatka muokkausta",
  fullBpKeptEditing: "Seuraava tallennus yhdistää muutoksesi uudempaan versioon. Jos wizard muutti samaa osiota, tallennus estetään.",
  fullBpAgentBusy: "Wizard kirjoittaa vastausta. Tallenna uudelleen, kun se on valmis; tekstisi on tallessa.",
  fullBpConflict: "Ei tallennettu: myös wizard muutti näitä osioita: {sections}. Lataa uudempi versio ja tee muutoksesi siihen.",
  bpViewLeaveAsk: "Koko blueprintin editorissa on tallentamattomia muutoksia.",
  bpViewLeaveStay: "Palaa editoriin",
  bpViewLeaveDiscard: "Hylkää muutokset",
  fullBpUnchanged: "Ei muutoksia tallennettavaksi.",
  fullBpAttention: "Wizard täydentää nämä seuraavassa vastauksessaan:",
  wsFormName: "Nimi",
  wsFormDescription: "Kuvaus",
  wsFormSteps: "Prosessin vaiheet",
  wsFormStepType: "Tyyppi",
  wsFormStepComponent: "Komponentti",
  wsFormStepComponentNone: "Ei komponenttia",
  wsFormStepDescription: "Kuvaus",
  wsFormAddStep: "Lisää vaihe",
  wsFormRemoveStep: "Poista vaihe",
  wsFormDragStep: "Siirrä vaihetta: vedä tai käytä nuolinäppäimiä",
  wsFormDevJson: "Kehittäjänäkymä (JSON)",
  wsFormEmptySteps: "Ei vaiheita vielä. Lisää ensimmäinen vaihe.",
  wsFormTypeHint:
    "Syöte tai tulos: mitä ratkaisu saa tai antaa. Tekoäly: tekoälyn tekemä vaihe. Ihmisen tarkistus: ihminen tarkistaa tai hyväksyy.",
  wsFormComponentHint:
    "GAIK-komponentti joka toteuttaa vaiheen (valinnainen).",
  wsFormExpandStep: "Näytä vaiheen tiedot",
  wsFormCollapseStep: "Piilota vaiheen tiedot",
  wsFormStepSettings: "Asetukset",
  wsFormSettingAdd: "Lisää asetus",
  wsFormSettingRemove: "Poista asetus",
  wsFormSettingKeyPlaceholder: "avain (esim. model)",
  wsFormSettingValuePlaceholder: "arvo (esim. gpt-4o)",
  planComponentLabel: "Komponentti",
  planSettingsLabel: "Asetukset",
  planHiddenSettingsOne: "1 tekninen asetus piilotettu",
  planHiddenSettingsMany: "{n} teknistä asetusta piilotettu",
  planEmptySteps: "Ei vielä vaiheita. Lisää ne Muokkaa-painikkeella tai pyydä wizardia chatissa.",
  planSchema: {
    title: "Poimittavat tiedot",
    countOne: "1 kenttä",
    countMany: "{n} kenttää",
    required: "Pakollinen",
    types: { text: "Teksti", enum: "Valinta", date: "Päivämäärä", number: "Luku", boolean: "Kyllä/ei" },
    allowed: "Arvot:",
  },
  planSchemaEdit: {
    edit: "Muokkaa kenttiä",
    name: "Nimi",
    type: "Tyyppi",
    values: "Arvot pilkuilla erotettuina",
    add: "Lisää kenttä",
    remove: "Poista kenttä {name}",
    unnamed: "ilman nimeä",
    problems: {
      name: "Anna jokaiselle kentälle nimi.",
      duplicate: "Kahdella kentällä on sama nimi.",
      values: "Anna valintakentälle vähintään yksi arvo.",
    },
    message: {
      intro: "Muuta tulosskeeman kenttiä näin ja päivitä blueprint vastaamaan niitä:",
      add: "- Lisää kenttä \"{name}\": {details}",
      change: "- Kenttä \"{name}\": {details}",
      remove: "- Poista kenttä \"{name}\"",
      renamed: "uusi nimi \"{name}\"",
      type: "tyyppi {type}",
      required: "pakollinen",
      optional: "valinnainen",
      values: "arvot: \"{values}\"",
    },
  },
  specFields: {
    title: "Poimittavat kentät",
    empty: "Kenttiä ei ole vielä sovittu. Wizard ehdottaa ne chatissa.",
    allowed: "Sallitut arvot",
    missing: "Jos arvo puuttuu",
    leftEmpty: "Jätetään tyhjäksi",
    defaultValue: "Oletus: {value}",
    noDefault: "Ei oletusta",
    rule: "Poimintasääntö",
  },
  extractionProposal: {
    heading: "Mitä tietoja poimitaan?",
    headingTicket: "Mitä tietoja tikettiin poimitaan?",
    example: "Esimerkki",
    missing: "Jos tietoa ei mainita",
    leftEmpty: "Jätetään tyhjäksi",
    defaultValue: "Oletusarvo: {value}",
    noDefault: "Jätetään tyhjäksi",
    approve: "Hyväksy poimintaohje",
    approving: "Luodaan kenttämääritelmiä…",
    approveMessage: "Hyväksyn poimintaohjeen. Luo kenttämääritelmät tämän pohjalta.",
    requestChanges: "Pyydä muutoksia",
    chip: "Poimintaohje",
    requestPrefix: "Haluan muuttaa poimintaohjetta:",
    technicalDetails: "Tekniset määritelmät",
    technicalFieldId: "Kentän tunniste",
    technicalPrompt: "Poimintaohje (Markdown)",
    technicalSchema: "Kenttämääritelmät (Python)",
    sendFailed: "Hyväksyntä ei lähtenyt wizardille. Yritä uudelleen.",
  },
  pocRun: "Generoi PoC-paketti",
  pocRunHint: "Kokoaa blueprintistä ajettavan paketin: koodin, asetukset ja ohjeet.",
  pocRunning: "Generoidaan…",
  pocRerun: "Generoi paketti uudelleen",
  pocRunSandbox: "Aja testi",
  pocRunning2: "Ajetaan…",
  pocPhasePending: "Odottaa käynnistystä",
  pocPhaseRunning: "Käynnissä",
  pocPhaseSucceeded: "Ajo onnistui",
  pocPhaseWarnings: "Ajo päättyi, tarkista tulos",
  pocResultStale: "Aiemman paketin tulos",
  pocPhaseFailed: "Ajo epäonnistui",
  pocPhaseTimeout: "Ajo keskeytettiin 10 minuutin rajaan",
  pocRunError: "Ajoa ei voitu käynnistää",
  pocRunInterrupted: "Ajon seuranta keskeytyi",
  pocRunBusy: "Sandbox on varattu: käynnissä on jo niin monta ajoa kuin sallitaan. Yritä uudelleen hetken päästä.",
  pocRunAgain: "Aja testi uudelleen",
  pocRefineHint: "Jos tulos ei kelpaa, kerro chatissa, mitä muutetaan. Wizard korjaa paketin, ja voit ajaa testin uudelleen.",
  pocLogNoBackend: "PoC-pakettia ei voi generoida: wizard_api ei ole käytettävissä.",
  pocIdle: "Ei ajettu vielä. Testiajo kestää yleensä noin minuutin.",
  pocAutoRun: "Testiajo käynnistyy itsestään, kun paketti on tarkistettu. Se kestää yleensä noin minuutin.",
  pocAutoRunCheckingWithFiles: "Pakettia tarkistetaan. Testiajo tiedostolla {files} käynnistyy automaattisesti tarkistuksen jälkeen.",
  pocAutoRunQueued: "Testiajo jonossa tiedostolla {files}…",
  pocAutoRunNeedsInput: "Lisää testitiedosto, niin ensimmäinen testiajo käynnistyy automaattisesti.",
  pocAutoRunNeedsOwnInput: "Valmis esimerkkitiedosto: {files}. Ajo ei käynnisty sillä itsestään — lisää oma testitiedosto automaattista ajoa varten tai paina Aja testi.",
  pocAutoRunMissingSlots: "Lisää vielä: {missing}. Testiajo käynnistyy sen jälkeen automaattisesti.",
  pocProgress: {
    queued: "Odottaa testiajopaikkaa…",
    starting: "Käynnistetään testiajoa…",
    transcribing: "Litteroidaan äänitiedostoa tekstiksi…",
    enhancing: "Siistitään ja tarkennetaan litterointia…",
    parsing: "Luetaan testiaineistoa…",
    extracting: "Poimitaan tietoja aineistosta…",
    validating: "Tarkistetaan tuloksia lähdeaineistoa vasten…",
    finalizing: "Kootaan tulosta…",
    working: "Käsitellään testiaineistoa…",
    logSummary: "Tekninen loki",
  },
  pocResultInputsChanged: "Testiaineisto on muuttunut tämän ajon jälkeen.",
  pocAutoRunHeld: "Testiajo käynnistyy, kun wizard on päivittänyt paketin. Voit myös ajaa sen nyt.",
  pocAutoRunBusy: "Sandbox on varattu. Testiajo käynnistyy itsestään, kun tilaa vapautuu.",
  pocResultFrom: "Aineisto: {files}",
  pocSources: {
    summary: "Lähteet: {verified}/{total} vahvistettu",
    show: "Näytä lähteet",
    hide: "Piilota lähteet",
    label: "Arvon lähde aineistossa",
    page: "s. {n}",
    more: "Näytä {n} lisää",
    verdicts: {
      verified: "Löytyy aineistosta sanasta sanaan",
      check: "Tarkista: arvoa ei löydy lainauksesta",
      reworded: "Aineistossa eri sanoin",
      unchecked: "Ei tarkistettu",
    },
  },
  pocGeneratedTitle: "Generoitu PoC-paketti",
  pocNotReadyTitle: "PoC-paketti ei ole valmis — puuttuu:",
  pocDownload: "Lataa työversio",
  pocNotGenerated:
    "PoC-pakettia ei ole vielä generoitu. Se syntyy kun wizard etenee Gate 3:een asti.",
  pocLoading: "Haetaan PoC-pakettia…",
  pocStepPackage: "Paketti",
  pocStepRun: "Testiajo",
  pocStepUse: "Kokeile ja ota käyttöön",
  pocSetupShow: "Paketti ja aineisto",
  pocSetupHide: "Piilota",
  pocPackageReady: "Valmis ajettavaksi",
  pocPackageHasErrors: "Paketissa on virheitä",
  pocFilesToggle: "Käyttöönottopaketin tiedostot ({n})",
  pocWorkOnly: "Vain työversiossa: {names}",
  pocRunElapsed: "Ajo käynnissä · {time}",
  pocRunSandboxHint: "Generoi paketti ensin.",
  pocNeedsPackage: "Avautuu, kun paketti on generoitu.",
  pocUseReady: "Testiajo onnistui.",
  pocUseCheck: "Testiajossa jäi tarkistettavaa: katso tulos ja kokeile sitten ratkaisua omilla tapauksilla tai aja testi uudelleen.",
  pocTestPageHint:
    "Tarvitset Python 3.11:n tai uudemman. Pura paketti, aja nämä komennot kansiossa poc ja avaa sitten selaimessa http://127.0.0.1:8000.",
  pocRunLocalReadme: "Pura paketti: sen README kertoo, miten ratkaisu ajetaan.",
  pocTryHereTitle: "Täällä wizardissa",
  pocRunLocalTitle: "Omalla koneella",
  pocDownloadHint: "Paketti esimerkkisyötteineen omalle koneelle ajettavaksi.",
  pocLogLines: "{n} riviä",
  pocSuccess: "Onnistui",
  pocFailed: "Epäonnistui",
  pocLogStart: "Käynnistetään eristetty PoC-ympäristö…",
  pocLogDeps: "Asennetaan riippuvuudet…",
  pocLogStep: "Suoritetaan vaihe:",
  pocLogStepOk: "valmis",
  pocLogValidate: "Validoidaan tulokset…",
  pocLogDone: "PoC valmis.",
  pocLogGenerating: "Generoidaan PoC-paketti hyväksytystä blueprintistä…",
  pocLogWrote: "Kirjoitettu",
  pocLogFailed: "PoC-paketin generointi epäonnistui.",
  errorGeneric: "Jotain meni pieleen palvelimella. Viite: {trace}",
  errorUnreachable: "Palvelin ei vastannut. Yritä hetken kuluttua uudelleen. Viite: {trace}",
  errorSandboxUnavailable: "Sandbox ei ole nyt käytettävissä. Viite: {trace}",
  pocLogAgentPackage:
    "Agentti on jo tuottanut PoC-paketin tässä keskustelussa — säilytetään se sellaisenaan.",
  pocInputsTitle: "Testiaineisto",
  pocInputsNeededTitle: "Ratkaisu tarvitsee",
  pocInputsReadTitle: "Ratkaisu lukee",
  pocInputKinds: {
    audio: "Äänite",
    document: "Asiakirja",
    text: "Tekstitiedosto",
    table: "Taulukko",
    data: "JSON-tiedosto",
    file: "Syötetiedosto",
  },
  pocInputSlotReady: "Valmis",
  pocInputSlotExampleOnly: "Vain esimerkki",
  pocInputSlotOptional: "valinnainen",
  pocInputCreateSample: "Luo esimerkkitiedosto",
  pocInputCreatingSample: "Luodaan esimerkkiä…",
  pocInputAudioManualHint: "Lisää äänitiedosto",
  pocInputsLoadError: "Testiaineiston lataus epäonnistui.",
  pocInputsRetry: "Yritä uudelleen",
  pocInputsEmpty: "Ei tiedostoja. Lisää esimerkkitiedosto, jota ratkaisu käsittelee.",
  pocInputUpload: "Lisää tiedosto",
  pocInputUploadTest: "Lisää testitiedosto",
  pocInputUploading: "Lisätään…",
  pocInputRemove: "Poista",
  pocInputExample: "Wizardin esimerkki",
  pocInputExampleHint:
    "Wizard teki tämän esimerkkitiedoston itse. Testiajo käynnistyy itsestään vasta omalla aineistollasi.",
  pocInputFailed: "Tiedoston lisäys epäonnistui",
  pocUploadNotFound: "Sessio tai PoC-paketti ei ollut enää saatavilla. Lataa sivu uudelleen.",
  pocUploadNoPackage: "Generoi PoC-paketti ensin, ennen kuin lisäät testiaineiston.",
  pocUploadSampleNotSupported:
    "Tälle syötetyypille (esim. ääni) ei voi luoda automaattista esimerkkitiedostoa. Lisää oma tiedosto.",
  pocUploadRejected: {
    name: "Tiedoston nimeä ei voi käyttää. Nimeä tiedosto uudelleen ja lisää se sitten.",
    empty: "Tiedosto on tyhjä.",
    storage: "Tiedostoa ei voitu tallentaa testiaineistoon.",
    unreadable: "Tiedostoa ei voitu lukea. Tarkista, että se on ehjä ja oikeaa tyyppiä.",
    too_many: "Testiaineistossa on jo niin monta omaa tiedostoasi kuin siihen mahtuu. Poista ensin jokin niistä.",
    other: "Tiedostoa ei voitu lisätä testiaineistoon.",
  },
  pocRunInputKind: {
    audio: "äänitiedosto ({list})",
    document: "asiakirja ({list})",
    file: "tiedosto ({list})",
  },
  pocRunInputMissing: "Testiaineisto puuttuu: ratkaisu tarvitsee {kind}. Lisää se vaiheessa 2 ja aja testi uudelleen.",
  pocRunInputMissingMore:
    "Testiaineistosta puuttuu vielä {kind} (nykyiset tiedostot: {present}). Lisää puuttuva tiedosto vaiheessa 2 ja aja testi uudelleen.",
  pocKeyFileRole: {
    guide: "Käyttöohje",
    entrypoint: "Pääohjelma",
    config: "Malliasetukset",
    prompt: "Mallin ohjeet",
    schema: "Tietomalli",
  },
  pocFileReadOnlyMark: "Vain luku",
  pocOpenReadme: "Avaa käyttöohje",
  pocBrowseFiles: "Selaa paketin tiedostoja",
  pocFrontendInclude: "Lisää pakettiin Next.js-käyttöliittymäpohja",
  pocFrontendIncludeHint:
    "Kehittäjälle: kansio frontend, jossa sovelluspohja ja ohje koodausagentille. Käynnistysohje on kansion README:ssä.",
  pocInputMetadataRemoved:
    "Tiedostosta poistettiin ennen tallennusta sen piiloteksti ({parts}). Itse kuva säilyi.",
  pocDeployable: "Lataa käyttöönottopaketti",
  pocOpenCases: "Kokeile ratkaisua omilla tapauksilla",
  pocOpenCasesHint: "Ei asennuksia: jokainen tapaus ajetaan täällä omalla aineistollasi, työnkulun roolien mukaan.",
  pocDeployableHint: "Käyttöönottopaketti avautuu, kun testiajo on onnistunut.",
  pocDeployableChanged:
    "Pakettia on muutettu onnistuneen testiajon jälkeen. Aja testi uudelleen, niin käyttöönottopaketin voi ladata.",
  pocFileOpen: "Avaa {name}",
  pocFileModeLabel: "Tiedoston näkymä",
  pocFileViewPreview: "Esikatselu",
  pocFileViewEdit: "Muokkaa",
  pocFileViewSource: "Lähde",
  pocFileLoading: "Avataan tiedostoa…",
  pocFileEditorLabel: "Tiedoston {name} sisältö",
  pocFileClose: "Sulje",
  pocFileSave: "Tallenna",
  pocFileSaving: "Tallennetaan…",
  pocFileSaved: "Tallennettu",
  pocFileDiscard: "Hylkää muutokset",
  pocFileUnsaved: "Tallentamattomat muutokset häviävät, jos suljet tiedoston.",
  pocFileKeepEditing: "Jatka muokkausta",
  pocFileDiscardClose: "Sulje tallentamatta",
  pocFileReadOnly: "Vain luku: tätä tiedostoa ei muokata käsin.",
  pocFileTypeReadOnly: "Vain luku: tämän tyyppistä tiedostoa ei voi muokata täällä.",
  pocFileCodeNeedsOwnKey: "Vain luku: koodia ja config.yaml-tiedostoa voi muokata täällä, kun testiajot käyttävät omaa avaintaan.",
  pocFileNotText: "Tiedostoa ei voi näyttää, koska se ei ole tekstiä.",
  pocFileTooLargeToOpen: "Tiedosto on liian suuri avattavaksi täällä (yli 256 kt). Se on mukana ladattavassa paketissa.",
  pocFileNotFound: "Tiedostoa ei enää ole paketissa.",
  pocFileLoadFailed: "Tiedoston avaaminen ei onnistunut. Yritä uudelleen.",
  pocFileSecrets:
    "Avaimia sisältäviä .env-tiedostoja ei tallenneta palvelimelle. Anna avaimet, kun lataat käyttöönottopaketin.",
  pocFileTooLargeToSave: "Tiedosto on liian suuri tallennettavaksi täällä (yli 256 kt).",
  pocFileConflict:
    "Tiedosto on muuttunut sen jälkeen, kun avasit sen: wizard on voinut kirjoittaa sen uudelleen. Muutoksiasi ei tallennettu.",
  pocFileConflictReload: "Avaa uusi versio",
  pocFileWizardBusy: "Wizard vastaa vielä ja voi muuttaa pakettia. Tallenna uudelleen, kun vastaus on valmis.",
  pocFileKeyValue:
    "Avainten arvoja ei tallenneta palvelimelle: jätä {names} tyhjäksi .env.example-tiedostossa ja anna arvo, kun lataat käyttöönottopaketin. Muutoksiasi ei tallennettu.",
  pocFileSaveFailed: "Tallennus ei onnistunut. Yritä uudelleen.",
  pocFileRetest: "Tallennus muuttaa pakettia: se tarkistetaan uudelleen, eikä aiempi testiajo enää päde.",
  pocFileReopens:
    "Tallennus avaa portin 3 uudelleen: paketti testataan ja hyväksytään uudestaan ennen käyttöönottoa.",
  pocEnvTitle: "Ympäristömuuttujat (.env)",
  pocEnvNote:
    "Avaimet pysyvät omalla koneellasi: ne lisätään ladattavaan pakettiin selaimessasi, eikä niitä lähetetä palvelimelle.",
  pocEnvOptional: "valinnainen",
  pocEnvNeeded: "tarvitaan",
  pocEnvRest: "Muut palveluntarjoajat ja asetukset ({n})",
  pocEnvShow: "Näytä arvo",
  pocEnvHide: "Piilota arvo",
  pocEnvAdd: "Lisää muuttuja",
  pocEnvName: "Muuttujan nimi",
  pocEnvValue: "Arvo",
  pocEnvRemove: "Poista muuttuja",
  pocEnvNameInvalid: "Nimessä voi olla kirjaimia, numeroita ja alaviivoja.",
  pocEnvDownloadFailed: "Paketin lataus ei onnistunut. Yritä uudelleen.",
  pocCheckRunning: "Tarkistetaan pakettia…",
  pocCheckFailed: "Tarkistus löysi virheitä, jotka kaatavat ajon:",
  pocCheckUnfinished: "Tarkistus ei valmistunut",
  pocCheckAgain: "Tarkista paketti uudelleen",
  pocResultTitle: "Ajon tulos",
  pocResultNone: "Ajo onnistui, mutta se ei kirjoittanut tulostiedostoja output/-kansioon.",
  pocResultChecksOk: "Lähdetarkistus läpi",
  pocResultChecksBad: "Lähdetarkistus: mahdollisia keksittyjä arvoja",
  pocResultChecksThese: "Tarkista nämä arvot lähteestä ennen kuin käytät tulosta.",
  pocResultChecksResult: "Tarkista tulos lähteestä ennen kuin käytät sitä.",
  pocResultShowRaw: "Näytä raakadata",
  pocResultOpenCases: "Avaa tapausnäkymä",
  pocResultRecord: "Tietue",
  pocResultDocument: "Dokumentti",
  pocResultTranscript: "Litterointi",
  pocResultFiles: "Tulostiedostot",
  pocResultSkipped: "{name} ({size}) on liian suuri ladattavaksi tästä.",
  pocResultLog: "Ajon loki",
  approving: "Hyväksytään…",
  gate1ChecklistTitle: "Kerätyt vaatimukset",
  gate1Answered: "kohtaa vastattu",
  pointAnswered: "Vastattu",
  pointOpen: "Vastaamatta",
  bcNotKnown: "Ei vielä tiedossa",
  gateApprovedWake: "Gate {n} hyväksytty paneelista, jatka.",
  noticeAgentBusy: "Wizard työskentelee vielä tässä vaiheessa. Odota sen vastausta chatissa ja yritä sitten uudelleen.",
  noticeGateNotReady: "Tätä gatea ei voi vielä hyväksyä: wizard ei ole tuottanut sitä, mitä gate tarkistaa. Jatka chatissa, kunnes wizard esittää tuloksen.",
  noticeGateMoved: "Sessio oli jo edennyt toisessa ikkunassa, joten päätöstäsi ei tallennettu. Tässä on session nykyinen tila.",
  noticePackageChanged:
    "PoC-paketti muuttui viimeisen onnistuneen testiajon jälkeen, joten hyväksyntää ei tallennettu. Aja testi uudelleen ja hyväksy sitten.",
  noticePackageChangedAction: "Siirry testiajoon",
  bcTitle: "Liiketoimintakonteksti",
  bcCurrentProcess: "Nykyprosessi",
  bcExpectedValue: "Odotettu arvo",
  bcKnowledgeProcesses: "Tietoprosessit",
  bcPainPoints: "Kipupisteet",
  bcUsers: "Käyttäjät",
  bcReviewers: "Tarkastajat",
  bcDomain: "Toimiala",
  bcKnowledgeProcessLabels: {
    knowledge_capture: "tiedon tallentaminen",
    knowledge_access: "tiedon haku",
    knowledge_synthesis: "tiedon yhdistäminen",
  },
  bcKnowledgeProcessHelp: {
    knowledge_capture: "Tarvittava tieto poimitaan dokumenteista, tallenteista ja viesteistä.",
    knowledge_access: "Vastaukset haetaan organisaation omista dokumenteista ja tietokannoista.",
    knowledge_synthesis: "Useasta lähteestä kootaan uusi dokumentti, esimerkiksi raportti tai tarjous.",
  },
  changeChoice: {
    knowledgeLegend: "Mitkä näistä pätevät?",
    knowledgeMessage: "Oikeat tietoprosessit: {choice}",
    knowledgeSent: {
      knowledge_capture: "tiedon tallentaminen (knowledge capture)",
      knowledge_access: "tiedon haku (knowledge access)",
      knowledge_synthesis: "tiedon yhdistäminen (knowledge synthesis)",
    },
    knowledgeOther: "Muu tai tarkennus",
    assumptionLegend: "Pitääkö oletus paikkansa?",
    holds: "Pitää paikkansa",
    holdsMessage: "Oletus pitää paikkansa. Merkitse se vahvistetuksi.",
    holdsNot: "Ei pidä paikkansa",
    holdsNotMessage: "Oletus ei pidä paikkansa.",
  },
  gate1ReviewEmpty: "Wizard ei ole vielä kirjannut tarkistettavaa. Jatka keskustelua chatissa.",
  gate1MissingContext: "Hyväksyntä tarvitsee vielä nämä tiedot. Kirjoita ne tähän tai merkitse, ettet tiedä.",
  asmTitle: "Avoimet oletukset",
  asmIntro:
    "Wizard kirjasi nämä, koska tietoa puuttui. Tarkista ne ennen hyväksyntää.",
  asmImpact: "Vaikutus: {impact}",
  asmImpactLabels: {
    component_selection: "komponenttien valinta",
    workflow_design: "työnkulun rakenne",
    security_constraint: "tietoturvavaatimukset",
    schema: "tietorakenne",
    data_structure: "tietorakenne",
    requirements: "vaatimukset",
    workflow: "työnkulku",
    low: "vähäinen",
    medium: "kohtalainen",
    high: "suuri",
  },
  asmUnconfirmed: "Vahvistamaton",
  asmConfirmed: "Vahvistettu",
  gatheringCollecting: "Kerätään vaatimuksia",
  gatheringPrompt:
    "Kerro chatissa, mitä haluat ratkaista. Wizard kysyy tarkentavat kysymykset ja täyttää vastauksistasi alla olevan listan. Kun lista on valmis, siirryt Gate 1 -tarkistukseen.",
  solutionDoneTitle: "Ratkaisu on valmis",
  solutionDone: "Paketissa ei ole syöteaineistoa eikä ajon tuloksia.",
  solutionDoneWarnings: "Viimeisessä testiajossa jäi tarkistettavaa.",
  solutionDoneDownload: "Lataa käyttöönottopaketti",
  solutionDoneNoRun: "Paketti avautuu PoC-välilehdellä, kun sandbox-ajo on onnistunut.",
  solutionDoneTry: "Kokeile ratkaisua omilla tapauksilla",
  phasesTitle: "Vaiheet",
  saved: "Tallennettu",
  gateWaiting: "Gate odottaa hyväksyntää",
  skipToContent: "Siirry pääsisältöön",
  sessionNameLabel: "Session nimi",
  chatInputLabel: "Viesti wizardille",
  hideChat: "Piilota keskustelu",
  chatQuestions: {
    open: "Vastaa kysymyksiin yksitellen ({count})",
    title: "Vastaa tässä",
    send: "Lähetä vastaukset",
    close: "Sulje",
    placeholder: "Vastaus",
    placeholderOther: "Tai kirjoita oma vastaus",
    skipButton: "Ohita",
    skipped: "Ohitettu",
    skipHint: "Tyhjät lähtevät ohitettuina.",
    failed: "Vastauksiasi ei lähetetty, ja ne ovat tallessa tässä.",
    intro: "Vastaukseni kysymyksiisi (kysymykset lainattuina):",
    line: "{n}. \"{question}\": {answer}",
    skip: "ohita",
  },
  showChat: "Näytä keskustelu",
  chatResize: "Muuta keskustelun leveyttä",
  chatWiden: "Levennä keskustelu",
  chatNarrow: "Kavenna keskustelu",
  phaseOf: "Vaihe {n}/{total}",
  wsTabHints: {
    flow: "Ratkaisun prosessi kaaviona",
    json: "Ratkaisun vaiheet ja niiden asetukset",
    poc: "Testaa ratkaisu esimerkkiaineistolla",
  },
  wsAiMark: "Ratkaisun, kaavion ja paketin on tuottanut tekoäly. Tarkista ne ennen käyttöä.",
  phaseProgressNav: "Wizard-vaiheet",
  streamFailed: "Vastauksen striimaus epäonnistui.",
  chatThinking: "Wizard miettii…",
  chatStarting: "Wizard käynnistyy. Tämä kestää hetken.",
  chatActivity: {
    write: "Kirjoitetaan tiedostoa",
    writeFile: "Kirjoitetaan {file}",
    read: "Luetaan tiedostoa",
    readFile: "Luetaan {file}",
    run: "Ajetaan tarkistusta",
    search: "Haetaan tietoa",
    work: "Työstetään vastausta",
    elapsed: "{s} s",
    steps: "Mitä wizard teki ({n})",
    files: {
      "use_case.blueprint.json": "ratkaisun suunnitelma",
      "blueprint.json": "ratkaisun suunnitelma",
      "output_schema.py": "poimittavat kentät",
      "output_schema_requirements.json": "poimittavat kentät",
      "extraction_requirements.md": "poiminnan ohjeet",
      "workflow.bpmn": "työnkulkukaavio",
      "workflow.mmd": "työnkulkukaavio",
      "run_poc.py": "testiohjelma",
      "config.yaml": "testin asetukset",
    },
    diagram: "Kaavio",
    diagramSteps: "Kaavio, vaiheet järjestyksessä: {steps}",
    diagramDrawing: "Piirretään kaaviota…",
    diagramExpand: "Suurenna",
    diagramClose: "Sulje",
    components: {
      line: "Ottaa: {inputs}. Tuottaa: {outputs}.",
      docs: "Dokumentaatio",
      artifacts: {
        answer: "vastaus",
        answer_with_citations: "lähdeviitteinen vastaus",
        audio: "ääni",
        classification: "luokitus",
        classification_result: "luokitus",
        document: "dokumentti",
        document_collection: "dokumenttikokoelma",
        docx: "Word-tiedosto",
        embeddings: "upotusvektorit",
        enhanced_transcript: "paranneltu litterointi",
        evaluation_report: "arviointiraportti",
        html: "HTML",
        image: "kuva",
        judgement: "arvio",
        normalized_evidence: "yhtenäistetty lähdeaineisto",
        paged_text: "sivutettu teksti",
        parsed_text: "jäsennetty teksti",
        pdf: "PDF",
        retrieved_chunks: "haetut tekstikatkelmat",
        structured_json: "jäsennelty data",
        tabular: "taulukkodata",
        text: "teksti",
        text_chunks: "tekstikatkelmat",
        transcript: "litterointi",
        url: "verkko-osoite",
        validation_report: "tarkistusraportti",
        vector_index: "vektori-indeksi",
        video: "video",
        word_document: "Word-tiedosto",
      },
    },
    panel: {
      gatePlaceholder: "Mitä Gate {n}:ssä pitää muuttaa?",
      referenceRemove: "Poista viittaus",
      stop: "Pysäytä",
      stopping: "Pysäytetään…",
      stopped: "Pysäytetty",
      background: "Taustasi",
      nonTechnical: "En ole tekninen",
      nonTechnicalText: BACKGROUND_SENTENCES.fi.nonTechnical,
      technical: "Tekninen",
      technicalText: BACKGROUND_SENTENCES.fi.technical,
      nonTechnicalHint: "Wizard kysyy arkikielellä ja ehdottaa oletukset teknisiin kohtiin.",
      technicalHint: "Wizard käyttää teknisiä termejä ja kysyy teknisistä valinnoista suoraan.",
      pace: "Kysymysten määrä",
      quick: "Nopea",
      quickText: PACE_SENTENCES.fi.quick,
      thorough: "Perusteellinen",
      thoroughText: PACE_SENTENCES.fi.thorough,
      quickHint: "Kysyy vain välttämättömän, mieluiten yhdellä kierroksella, ja olettaa loput.",
      thoroughHint: "Kysyy kaiken, mitä yksityiskohtien saamiseksi oikein tarvitaan.",
      start: {
        title: "Mitä haluat ratkaista?",
        lede: "Kuvaa ongelma. Wizard kysyy loput.",
        placeholder:
          "Kuvaa, miten työ tehdään nyt, mitä aineistoa siinä käytetään ja millaisen tuloksen haluat…",
        examples: "Esimerkkejä",
        exampleList: [
          {
            title: "Ääniviestistä tiketiksi",
            prompt:
              "Kenttäasentajat jättävät vikailmoituksensa ääniviesteinä. Haluamme niistä rakenteiset huoltotiketit.",
          },
          {
            title: "Laskun kentät",
            prompt: "Haluamme poimia toimittajien PDF-laskuista keskeiset kentät.",
          },
          {
            title: "Kysymykset ohjeista",
            prompt: "Haluamme avustajan, joka vastaa kysymyksiin sisäisten ohjeidemme pohjalta.",
          },
          {
            title: "Raportti useasta lähteestä",
            prompt:
              "Haluamme koota moniosaisen raportin dokumenteista, litteroinneista ja datatiedostoista.",
          },
        ],
      },
      gateApproved: "Gate {n} hyväksytty",
      languageOffer: {
        fi: { label: "Vaihda suomeksi", message: "Jatka suomeksi." },
        en: { label: "Switch to English", message: "Continue in English." },
      },
    },
  },
  chatBusy:
    "Wizard vastaa vielä edelliseen viestiin — hetki, ja lähetä uudelleen.",
  chatErrors: {
    tooLong: "Viesti on liian pitkä. Lyhennä viestiä tai lataa aineisto PoC-välilehdellä.",
    capacity: "Wizard palvelee juuri nyt muita sessioita. Yritä hetken kuluttua uudelleen.",
    agentBusy:
      "Sinulla on jo niin monta wizard-sessiota työn alla kuin sallitaan. Odota, että jokin niistä vastaa, ja yritä sitten uudelleen.",
    rateLimited: "Lähetät viestejä nopeammin kuin wizard sallii. Odota hetki ja lähetä uudelleen.",
    turnLimit:
      "Wizard pysähtyi, koska yhden viestin askelraja tuli täyteen. Kirjoita esim. ”jatka”, niin se jatkaa.",
    usageSession:
      "Tämän session käyttöraja on täynnä. Työ on tallessa: voit yhä lukea sen ja ladata paketin. Jatka uudessa sessiossa.",
    usageUser: "Tunnuksesi käyttöraja on täynnä. Pyydä uusi tunnus ylläpitäjältä.",
    usageDeployment: "Wizardin tämän kuun käyttöraja on täynnä. Ota yhteys ylläpitäjään.",
  },

  phases: [
    "Aloitus",
    "Vaatimusten keruu",
    "Spesifikaatio",
    "Gate 1: vaatimukset",
    "Skeeman suunnittelu",
    "Komponenttivalinta",
    "Blueprint-kokoaminen",
    "Visuaalinen työnkulku (BPMN)",
    "Gate 2: ratkaisun rakenne",
    "PoC",
    "Gate 3: testiajo",
    "Dokumentaatio",
    "Gate 4: luovutus",
  ],
  gates: {
    locked: "Lukittu",
    pending: "Odottaa hyväksyntää",
    approved: "Hyväksytty",
    rejected: "Hylätty",
  },
  loginErrors: {
    credentials: "Väärä tunnus tai salasana.",
    unavailable: "Kirjautuminen ei ole nyt käytettävissä.",
    signup: "Rekisteröinti epäonnistui.",
    pending:
      "Tunnuksellasi ei ole nyt pääsyä wizardiin. Pääsy avautuu, kun sähköpostiosoite on vahvistettu ja GAIK-demon ylläpito on hyväksynyt tunnuksen. Aiemmat sessiosi säilyvät.",
  },
  loginMessages: {
    "signed-up":
      "Rekisteröinti onnistui. Tarkista sähköpostisi vahvistuslinkki, jos sähköpostivahvistus on päällä.",
  },
};

const en: Dict = {
  locale: "en",
  appName: "GAIK Solution Wizard",
  signOut: "Sign out",

  // ==== lane:shell ====
  nowSteps: [
    "Describe in the chat how the work is done today, the material it uses and the result you want.",
    "Answer the wizard's questions in the chat. You can skip anything you don't know.",
    "Check the specification the wizard sums up in the chat and the fields to extract below. Say if anything is missing.",
    "Check the gathered requirements and the open assumptions.",
    "The wizard proposes the fields to extract in the chat. Confirm them or say what to add, remove or rename.",
    "The wizard picks a component for each step and explains the choice in the chat. Ask if anything puzzles you.",
    "The wizard assembles the solution design and asks in the chat about roles and exceptions. You can also edit it on the {json} tab.",
    "Check the steps, roles and exception paths on the {flow} tab. Ask for changes in the chat.",
    "Check the workflow and the blueprint.",
    "The test run starts on the {poc} tab once the package is ready. You can add your own test material and run it again.",
    "Check the test run's result on the {poc} tab. Say in the chat if something should change.",
    "The wizard updates the documentation and tells you in the chat what the package holds.",
    "Download the deployment package from the {poc} tab and check its documentation.",
  ],
  nowGate3Run: "The test succeeded. Check the result on the {poc} tab, then choose {approve} or {request}.",
  nowGate3Changed: "The PoC package changed after the test that succeeded. Run the test again on the {poc} tab, and the test run can be approved.",
  nowDone: "Every gate is approved. Download the deployment package, or try the solution on your own cases.",
  nowDoneNoRun: "Every gate is approved. Run a test on the {poc} tab, and the deployment package can be downloaded.",
  nowGateApproved: "Gate {n} is already approved. Move on to the next step.",
  gateTopics: ["Requirements", "Solution design", "Test run", "Handover"],
  gateDecisions: [
    "Approve the requirements",
    "Approve the solution design",
    "Approve the test run",
    "Approve the handover",
  ],
  gateApproveShort: "Approve",
  gateApproveNotes: [
    "After approval the wizard designs the solution from these requirements.",
    "After approval the wizard builds the PoC package from this design.",
    "After approval the wizard finishes the documentation and the deployment package.",
    "Approving completes the work, and the deployment package can be downloaded.",
  ],
  gateChecks: [
    [
      "Business context: current process and expected value",
      "Gathered requirements and the specification",
      "Open assumptions",
    ],
    [
      "Components step by step",
      "Blueprint: steps, inputs and outputs",
      "Workflow diagram and roles",
    ],
    [
      "The PoC package",
      "A successful test run on sample material",
      "The result's fields match what you expect",
    ],
    ["Documentation", "Deployment package"],
  ],
  gateChecksTitle: "At approval you check:",
  gateChip: "Gate {n} · {topic}",
  gateRequestChanges: "Request changes",
  gateRequestPrefix: "Change request before approving Gate {n} ({topic}):",
  gateChange: "Change",
  gateChangeLabel: "Change the approved stage: {topic}",
  gateChangePrefix: "I want to change the approved stage Gate {n} ({topic}):",
  gateReopen: {
    question:
      "Reopen Gate {n}? You approve it again after the change, and the gates after it too.",
    confirm: "Reopen",
    cancel: "Cancel",
    working: "Reopening…",
    busy: "The wizard is still replying. Wait for its reply, then try again.",
    failed: "The gate could not be reopened. Try again.",
  },
  gateReopenedByUser:
    "Gate {n} ({topic}) is reopened for a change. Say in the chat what to change, and approve the gate once the change is made. After that you approve the gates after it again too.",
  gateReopenedByWizard:
    "The wizard reopened Gate {n} ({topic}) for the change you asked for. Check the change and approve the gate. After that you approve the gates after it again too.",
  gateReopenedByChange:
    "Gate {n} ({topic}) was reopened, because the change you asked for in the chat changed what it had approved. Check the change and approve the gate. After that you approve the gates after it again too.",
  gateRejected: "This gate was rejected. Request changes, or approve once the fixes are in.",
  gateStaleResult: "The result is of an earlier package. Approve once a run of the current package has succeeded.",
  gateShowMe: "Show on the page",
  gateShowMeName: "Show me the approval on the page",
  gatePanelDismiss: "Hide approval panel",
  gatePanelShow: "Show actions",
  gatePanelWaiting: "{topic} awaiting approval",
  gate1Answer: {
    notKnown: "Not known",
    notKnownItem: "Not known: {item}",
    send: "Send to the wizard",
    working: "The wizard is recording your answers…",
    failed: "The answers did not reach the wizard. Try again.",
    messageIntro: "Here is what Gate 1 was still missing:",
    messageAnswer: "- {item}: {answer}",
    messageNotKnown:
      "- {item}: I do not know this. Write your best estimate from the conversation there and record it as an open assumption, so that Gate 1 can be approved.",
  },
  changeHere: {
    change: "Change",
    item: "Change: {item}",
    field: "What is correct?",
    send: "Send to the wizard",
    cancel: "Cancel",
    working: "The wizard is working on the change…",
    failed: "The change did not reach the wizard. Try again.",
  },
  asmChip: "Assumption {n}",
  asmPrefix: "About assumption {n}, quoted: \"{text}\"",
  bcPrefix: "About the business context item {field}, quoted: \"{text}\"",
  // ==== end lane:shell ====

  // ==== lane:tabs ====
  wsTabNow: "Now",
  wsTabLocked: "locked",
  planEdit: "Edit the diagram",
  planEditBlueprint: "Edit blueprint",
  blueprintEditCost: "The package to test is built from this blueprint: a change needs a new package and a test run.",
  planPreparing: "The wizard is preparing the solution's structure. It appears here when it is ready.",
  planPreparingSteps: "The wizard is preparing the solution's steps. They appear here when ready.",
  wsFormDragOnly: "The order can be changed once there are two steps",
  bcAdd: "Add",
  bcAddItem: "Add: {item}",
  bcAddField: "What should it say?",
  bcAddPrefix: "About the business context item {field}, which is not recorded yet.",
  planDone: "Done",
  planAskInChat: "Change in chat",
  planStepRefLabel: "Step {n} · {name}",
  planStepRefPrefix: 'About process step {n} (id {id}), quoted: "{name}"',
  planDetails: "Component and settings",
  pocLocked: "Opens when Gate 2 is approved",
  pocPackageDetails: "Package details",
  pocRegenConfirm: "A new package replaces the current one.",
  pocRegenReplace: "Replace package",
  pocCancel: "Cancel",
  pocResultEmpty: "The result shows here after the test run.",
  pocResultYes: "Yes",
  pocResultNo: "No",
  pocResultEmptyList: "None",
  pocResultPercent: "{n}%",
  pocResultNeedsReview: "Needs review",
  pocResultShow: "Show",
  pocResultHide: "Hide",
  pocResultDownloadFile: "Download {name}",
  // ==== end lane:tabs ====

  // ==== lane:editors ====
  bpmnFitView: "Fit to view",
  flowFullView: "Enlarge the diagram",
  flowFullViewExit: "Shrink the diagram",
  bpmnMinimap: "Diagram minimap",
  bpmnShowData: "Show data",
  bpmnResetLayout: "Reset layout",
  bpmnResetLayoutTitle: "Reset the diagram layout?",
  bpmnResetLayoutBody:
    "The steps and flows you moved go back to where the diagram first drew them. The steps and their content do not change. This covers the diagram drawn with data objects and the one drawn without them.",
  bpmnResetLayoutConfirm: "Reset layout",
  bpmnResetLayoutDone: "Layout reset.",
  bpmnPaletteAddTask: "Add a step at the end of the process",
  bpmnPaletteConnect: "Connect steps: drag from one step to another",
  bpmnPadRename: "Rename",
  bpmnPadDelete: "Delete",
  bpmnPadAppend: "Add a step after this one",
  bpmnPadMoveEarlier: "Move earlier",
  bpmnPadMoveLater: "Move later",
  bpmnMoveBlockedByData: "Cannot move: \"{user}\" uses data that \"{maker}\" makes.",
  bpmnPadConnect: "Connect to another step",
  bpmnDerivedElement:
    "This part is drawn from other parts of the blueprint, so it is not edited on the diagram. Ask the wizard to change it.",
  bpmnNeedsWizardApi: "Read only: editing the diagram needs the wizard service, which is not running now.",
  bpmnNeedsDraft:
    "Read only: the diagram can be edited once the wizard has written the first blueprint. Until then, make changes in the simple diagram.",
  bpmnCannotUndo: "The last change cannot be undone.",
  bpmnTooLarge: "The change is too large to save.",
  opRefusalUnsupportedEdit: "Not saved: this change cannot be made here. Ask the wizard for it in the chat.",
  opRefusalNotFound: "The change was not made: the target was not found. The blueprint may have changed, so reload the view.",
  opRefusalLastStep: "The step was not removed: the workflow needs at least one step.",
  opRefusalUnknownStep: "The change was not made: the chosen step does not exist.",
  bpmnRenameStepGone: "The name “{name}” was not saved: the step was removed elsewhere.",
  bpmnEditStepGone: "The change to the step was not saved: the step was removed elsewhere.",
  bpmnTypeStepIsDecision: "The type of “{name}” was not changed: a change made elsewhere made it a decision.",
  bpmnPadChangeType: "Change the step's type",
  bpmnStepDescription: "Description",
  bpmnStepDescriptionCount: "{n} / {max} characters",
  bpmnStepSaveHint: "Enter or leaving the field saves, Esc cancels.",
  bpmnStepNeedsComponent: "This AI step needs a component: ask the wizard to choose one.",
  bpmnPaletteAddLane: "Add a lane",
  bpmnNewLaneName: "New lane",
  bpmnPadRenameLane: "Rename the lane",
  bpmnPadRemoveLane: "Remove the lane",
  bpmnLaneInUse: "The lane was not removed: it has steps in it. Move them to another lane first.",
  bpmnPadAddDecision: "Add a decision after this",
  bpmnPadEditDecision: "Edit the decision",
  bpmnPadRemoveDecision: "Remove the decision",
  bpmnDecisionAddTitle: "Add a decision",
  bpmnDecisionEditTitle: "Edit the decision",
  bpmnDecisionHelp:
    "A decision splits the process into branches. Give each branch a condition and the step it leads to. A decision has {min} to {max} branches.",
  bpmnDecisionName: "Name of the decision",
  bpmnDecisionBranch: "Branch {n}",
  bpmnDecisionCondition: "Condition",
  bpmnDecisionTarget: "Leads to",
  bpmnDecisionEnd: "End case",
  bpmnDecisionStopNote: "Ends the whole case immediately, including parallel work. No later report or delivery steps run.",
  bpmnDecisionEndReportDelivery: "Done: report and delivery",
  bpmnDecisionEndReport: "Done: report",
  bpmnDecisionEndDelivery: "Done: delivery",
  bpmnDecisionEndNoteReportDelivery:
    "Done goes through the report and the delivery. If handling ends without a result, add a rejection path.",
  bpmnDecisionEndNoteReport: "Done goes through the report. If handling ends without a result, add a rejection path.",
  bpmnDecisionEndNoteDelivery:
    "Done goes through the delivery. If handling ends without a result, add a rejection path.",
  bpmnDecisionEndNoteSuccess: "Done completes the process successfully. To end without a result, add a rejection path.",
  bpmnDecisionEndReportComplete: "The report is already complete at this point.",
  bpmnDecisionEndReportConditional: "If this branch skips the report step, a report can be added at the end.",
  bpmnDecisionEndDeliveryComplete: "The workflow’s own delivery steps have already run at this point.",
  bpmnDecisionEndDeliveryConditional: "If this branch skips a delivery step, a delivery can be added at the end.",
  bpmnDecisionAddBranch: "Add a branch",
  bpmnDecisionRemoveBranch: "Remove branch {n}",
  bpmnDecisionSameTarget: "Every branch leads to the same place: pick another step for at least one.",
  bpmnDecisionSave: "Save the decision",
  bpmnDecisionCancel: "Cancel",
  bpmnLoopRefused:
    "The change was not made: the process would then loop back to an earlier step. A branch cannot lead back; add a rework path to the step instead.",
  bpmnPadAddRework: "Add a rework path",
  bpmnPadEditRework: "Edit the path",
  bpmnPadRemoveRework: "Remove the path",
  bpmnReworkAddTitle: "Add a rework path",
  bpmnReworkEditTitle: "Edit the path",
  bpmnReworkHelp:
    "When the condition holds, the work goes back to this step or an earlier one to be fixed, or the process ends (a rejection).",
  bpmnReworkName: "Name of the path",
  bpmnReworkCondition: "Condition",
  bpmnReworkOutcome: "Then",
  bpmnReworkBackTo: "Back to step: {step}",
  bpmnReworkEnd: "The process ends",
  bpmnReworkSave: "Save the path",
  bpmnPadRenameDataObject: "Rename the data object",
  bpmnPadConnectData: "Connect to a step: the step uses the data object",
  bpmnDataSecondProducer:
    "The change was not made: another step already makes this data object. One step makes a data object.",
  bpmnDataStillUsed:
    "The link was not removed: this step is the only one that makes the data object, and another step uses it. Remove that use first.",
  bpmnDataAlreadyLinked: "The change was not made: the step is already linked to this data object.",
  bpmnDataOnlyProducer:
    "The link was not removed: this step is the only one that makes this data object, so the link stays.",
  bpmnStepLane: "Lane (who does it)",
  bpmnStepLaneDefault: "Default for its type",
  bpmnUndo: "Undo",
  bpmnUndone: "The last change was undone.",
  bpmnNothingToUndo: "Nothing to undo.",
  bpmnAgentBusy: "The wizard is replying. Make the change again once the reply is done.",
  bpmnOpRefusedField: "The change was not made: check the {field}.",
  bpmnOpRefused: "The change could not be made.",
  bpmnDataOrderRefused: "The change was not made: a step must come after the step that makes the data it uses.",
  bpmnConnectRefused:
    "Only steps can be connected. Boxes drawn from the blueprint, decisions, and the start and end are joined for you.",
  bpmnConnectRefusedData: "A data object can only be connected to a task step, not a decision.",
  bpmnDerivedFlow: "This arrow is drawn from the blueprint and cannot be deleted on the diagram. Ask the wizard to change it.",
  bpmnDerivedPdf: "Drawn because the solution's output includes a PDF report. Ask the wizard to change it.",
  bpmnDerivedSend: "Drawn because the solution sends its result to another system. Ask the wizard to change it.",
  bpmnDerivedApproval:
    "The decision after a human review, drawn from the review step. Change the review step or ask the wizard.",
  bpmnDerivedChatPrefix: "About the diagram element {name}, drawn from the blueprint: ",
  bpmnEditHelp: "Each change saves at once. Undo takes back the last one.",
  blueprintFieldNames: {
    step_id: "step",
    name: "step name",
    after: "previous step",
    before: "next step",
    source: "step the arrow starts from",
    target: "step the arrow ends at",
    type: "step type",
    description: "step description",
    lane_id: "lane",
    decision_id: "decision",
    branches: "decision's branches",
    condition: "branch condition",
    attached_to: "step the path is on",
    outcome: "where the path leads",
    exception_id: "path",
    artifact_id: "data object",
    label: "data object's name",
    role: "how the step uses the data object",
  },
  bpmnSaved: "Saved. The wizard sees the change from your next chat message.",
  bpmnStepTitle: "Step {n}",
  editorRetry: "Try again",
  flowViewLabel: "View",
  flowViewDiagram: "Diagram",
  flowViewList: "List",
  stepChatAsk: "Ask the wizard to change step {name}",
  stepChatButton: "Change in chat",
  stepChatShort: "Change",
  stepChatLabel: "Step {n} · {name}",
  stepChatPrefix: 'About process step {n} (id {id}), quoted: "{name}"',
  formUnsavedStepName: "Not saved: give the step a name",
  formUnsavedName: "Not saved: give the blueprint a name",
  formStepDeleted: "Step deleted",
  formUndo: "Undo",
  formTechDetails: "Technical settings",
  formKeepMine: "Save my changes",
  formTakeNewer: "Take the newer version",
  formDoneUnsaved: "The form stays open because its changes could not be saved.",
  formMoveStepUp: "Move the step up",
  formMoveStepDown: "Move the step down",
  // ==== end lane:editors ====

  // ==== workflow flow view ====
  flowViewBpmn: "Open as BPMN",
  flowCanvasLabel: "The workflow as a diagram: the steps in order",
  flowAskWizard: "Ask the wizard to change this step",
  flowAddStepAfter: "Add a step after this",
  flowAddReviewAfter: "Add a human review after this",
  flowNewStepName: "New step",
  flowOutcomeApproved: "Approves",
  flowOutcomeNext: "Approves: on to step {n}",
  flowSaveNote: "Blueprint updated from the Workflow tab's diagram",
  flowOutcomeDone: "Approves: done",
  flowOutcomeEnds: "Rejects: the process ends",
  flowOutcomeReturns: "Rejects: back to step {n}",
  flowLocked: "Read-only: a change needs a new package and test run. Pick a step and ask the wizard to change it.",
  flowEditDone: "Done editing",
  flowEditDoneWaits: "Save or discard the changes first.",
  flowEditHelp: "Each change is saved at once, and the wizard sees it from your next chat message.",
  flowChangedElsewhere: "The blueprint changed elsewhere, so your change was not saved. The diagram now shows the new version.",
  flowUpdatedFromChat: "Updated from the chat",
  flowUpdatedElsewhere: "Updated to the latest version",
  flowBlueprintVersion: "blueprint version {n}",
  // ==== end workflow flow view ====

  // ==== lane:chat ====
  gatheringAsk: "Answer in the chat",
  gatheringAskChip: "Point {n} · {question}",
  gatheringAskPrefix: "Answer to checklist point {n}, quoted: \"{question}\"",
  // ==== end lane:chat ====

  loginSubtitle: "Sign in to continue",
  loginAiNotice:
    "The wizard is an AI assistant: its replies and the drafts it produces are generated by AI.",
  devHintPre: "Dev mode on. Sign in with",
  devHintPost: "(prefilled below).",
  email: "Email",
  password: "Password",
  login: "Sign in",

  privacyLink: "Privacy notice",
  helpLink: "Help",
  gaikDemosLink: "GAIK demos",
  signUpInDemo: "No account? Make one in the GAIK demo",
  pocInputReminder:
    "Use synthetic or anonymised material. Do not upload personal data unless it is needed.",
  exportSessionOpen: "Download the session's data as a ZIP file",
  searchSessions: "Search sessions",
  searchSessionsPlaceholder: "Search by name",
  noSearchResults: "No sessions match \"{q}\".",
  clearSearch: "Show all",
  dayToday: "Today",
  dayYesterday: "Yesterday",
  dayThisWeek: "Last 7 days",
  dayEarlier: "Earlier",
  deleteSessionOpen: "Delete",
  deleteSessionTitle: "Delete session permanently",
  deleteSessionBody:
    "The session, its conversation, blueprints, uploaded files and run results are deleted. This cannot be undone.",
  deleteSessionConfirmLabel: "Type the session name to confirm",
  deleteSessionConfirm: "Delete permanently",
  deleteSessionCancel: "Cancel",
  deleteSessionMismatch: "The name does not match.",
  deleteSessionBusy: "The wizard is still responding. Try again in a moment.",
  deleteSessionProtected: "This session cannot be deleted because an operator is keeping it.",
  deleteSessionFailed: "The session could not be deleted. Try again.",
  sidebarLabel: "Sidebar",
  sessionsNav: "Sessions",
  newSession: "New session",
  sidebarCollapse: "Collapse sidebar",
  sidebarExpand: "Open sidebar",
  sidebarClose: "Close sidebar",
  sessionActions: "Actions: {title}",
  renameSession: "Rename",
  renameFailed: "The name could not be saved.",
  exportSessionShort: "Download ZIP",
  noSessions: "No sessions yet.",
  sessionsLoadFailed: "The sessions could not be loaded.",
  accountLabel: "Account",
  languageLabel: "Language",
  startFailed: "The session could not be started. Try again.",
  sessionLimit:
    "Your account has as many sessions in progress as it allows. Finish one (approve its last gate) or remove one you no longer need.",
  recordingChoice: {
    title: "May this session's data and messages be stored?",
    body: "If you allow it, durations, token counts, costs and step statuses are stored to monitor and improve the wizard, and so is the text of your messages and the wizard's replies. The service's general metrics and error logs are collected for every session, without a session id. The answer cannot be changed later.",
    allow: "Store it",
    decline: "Do not store",
    failed: "The answer could not be saved. Try again.",
    waiting: "Answer the question above first",
    inForceStored: "This session was already answered: its usage data is stored, the text of messages is not. The answer cannot be changed.",
    inForceStoredText: "This session was already answered: its data and the text of messages are stored. The answer cannot be changed.",
    inForceStoredUnknown: "This session was already answered: storing is allowed. The answer cannot be changed.",
    inForceNotStored: "This session was already answered: its data and messages are not stored. The answer cannot be changed.",
  },
  sessionNotFound: "Session not found.",
  done: "Done",
  step: "Step",
  untitledSession: "Untitled session",
  updated: "Updated",

  chat: "Chat",
  chatPlaceholder:
    "Chat panel (placeholder). Requirements gathering and gate approvals go here.",
  chatGreeting:
    "Hi! I'm an AI assistant. Describe your business problem and I'll help shape it into a GenAI use case.",
  chatAiNotice: "Replies are generated by AI. Check them before use.",
  chatAssistantLabel: "AI assistant",
  chatInputPlaceholder: "Type a message…",
  chatSend: "Send",
  chatMockReplyPre: "Thanks for your message. I've logged it under step ",
  chatMockReplyPost:
    ". (Mock reply — the real agent will be wired in later.)",
  workspace: "Workspace",
  activeBlueprint: "Active blueprint",
  phaseUpper: "STEP",
  workspacePlaceholder:
    "BPMN canvas / JSON blueprint / PoC / documentation (placeholder). This step's content renders here.",
  wsTabFlow: "Workflow",
  wsTabJson: "Blueprint",
  wsTabPoc: "PoC",
  wsBlueprintGoal: "Goal",
  wsStepAi: "AI step",
  wsStepHuman: "Human review",
  wsStepIo: "Input or output",
  wsBpmnLoading: "Loading the diagram…",
  wsBpmnError: "The diagram could not be loaded.",
  wsStepList: "Process steps",
  wsBpmnSaving: "Saving…",
  wsBpmnSaveError: "Save failed",
  wsBpmnSaved: "Saved",
  wsBpmnZoomIn: "Zoom in",
  wsBpmnZoomOut: "Zoom out",
  wsBpmnToolbar: "View and zoom",
  wsBpmnPropertiesName: "Name",
  wsBpmnPropertiesType: "Type",
  wsBpmnPropertiesClose: "Close",
  wsBpmnTypeNames: {
    "bpmn:Task": "Task",
    "bpmn:UserTask": "Task for a person",
    "bpmn:ServiceTask": "System task",
    "bpmn:ScriptTask": "Automatic task",
    "bpmn:SendTask": "Send task",
    "bpmn:ManualTask": "Manual task",
    "bpmn:CallActivity": "Subprocess",
    "bpmn:ExclusiveGateway": "Decision",
    "bpmn:ParallelGateway": "Parallel branches",
    "bpmn:InclusiveGateway": "Merge active branches",
    "bpmn:StartEvent": "Start",
    "bpmn:EndEvent": "End",
    "bpmn:IntermediateThrowEvent": "Intermediate event",
    "bpmn:DataObjectReference": "Data object",
    "bpmn:DataStoreReference": "Data store",
    "bpmn:SequenceFlow": "Flow",
    "bpmn:Lane": "Role",
    "bpmn:Participant": "Process",
  },
  wsSavedPocNote: "The blueprint was updated, but the PoC package does not update by itself.",
  wsJsonSaving: "Saving…",
  wsJsonSaveError: "Save failed",
  wsJsonSaved: "Saved",
  wsJsonInvalid: "Not saved: the JSON is not valid",
  wsJsonChangedElsewhere: "The blueprint changed elsewhere while your changes were not saved yet.",
  wsJsonInvalidDraft: "Not saved: the blueprint is not valid at {field}.",
  wsJsonReadonlySection: "Not saved: the {field} section is kept by the wizard and cannot be edited here.",
  bpViewLabel: "Blueprint view",
  bpViewSteps: "Workflow steps",
  bpViewFull: "Full blueprint",
  fullBpLoading: "Loading the blueprint…",
  fullBpNeedsApi: "The full blueprint is shown when the wizard's server is in use. It is not in this mode.",
  fullBpNoDraft: "There is no blueprint yet. It is shown here once the wizard has written it.",
  fullBpLoadError: "The blueprint could not be loaded.",
  fullBpDownload: "Download JSON",
  fullBpAdvanced: "Advanced: edit JSON",
  fullBpEditorLabel: "The blueprint as JSON",
  fullBpReadonly: "read-only",
  fullBpEditHelp: "The shaded sections are kept by the wizard and cannot be edited. Your change is saved when you press Save.",
  fullBpLockedEdit: "This part is read-only. It is changed through the chat or the form.",
  fullBpSave: "Save",
  fullBpCancel: "Cancel",
  fullBpParseError: "Not saved: the JSON is not valid at line {line}, column {column}.",
  fullBpNotObject: "Not saved: the blueprint must be a JSON object ({ … }).",
  fullBpRefused: "Not saved: {field}: {message}",
  fullBpChangedElsewhere: "The blueprint changed elsewhere, so your change was not saved. Your text is still in the editor.",
  fullBpReload: "Load the newer version (discard my changes)",
  fullBpKeepEditing: "Keep editing",
  fullBpKeptEditing: "Your next save merges your changes into the newer version. If the wizard changed the same section, the save is refused.",
  fullBpAgentBusy: "The wizard is replying. Save again once it is done; your text is kept.",
  fullBpConflict: "Not saved: the wizard also changed these sections: {sections}. Load the newer version and make your change there.",
  bpViewLeaveAsk: "The full blueprint editor has changes that are not saved.",
  bpViewLeaveStay: "Back to the editor",
  bpViewLeaveDiscard: "Discard changes",
  fullBpUnchanged: "Nothing changed to save.",
  fullBpAttention: "The wizard completes these in its next reply:",
  wsFormName: "Name",
  wsFormDescription: "Description",
  wsFormSteps: "Process steps",
  wsFormStepType: "Type",
  wsFormStepComponent: "Component",
  wsFormStepComponentNone: "No component",
  wsFormStepDescription: "Description",
  wsFormAddStep: "Add step",
  wsFormRemoveStep: "Remove step",
  wsFormDragStep: "Move the step: drag it or use the arrow keys",
  wsFormDevJson: "Developer view (JSON)",
  wsFormEmptySteps: "No steps yet. Add the first step.",
  wsFormTypeHint:
    "Input or output: what the solution takes in or gives back. AI step: done by AI. Human review: a person checks or approves.",
  wsFormComponentHint: "GAIK component that implements the step (optional).",
  wsFormExpandStep: "Show step details",
  wsFormCollapseStep: "Hide step details",
  wsFormStepSettings: "Settings",
  wsFormSettingAdd: "Add setting",
  wsFormSettingRemove: "Remove setting",
  wsFormSettingKeyPlaceholder: "key (e.g. model)",
  wsFormSettingValuePlaceholder: "value (e.g. gpt-4o)",
  planComponentLabel: "Component",
  planSettingsLabel: "Settings",
  planHiddenSettingsOne: "1 technical setting hidden",
  planHiddenSettingsMany: "{n} technical settings hidden",
  planEmptySteps: "No steps yet. Add them with Edit, or ask the wizard in the chat.",
  planSchema: {
    title: "Fields to extract",
    countOne: "1 field",
    countMany: "{n} fields",
    required: "Required",
    types: { text: "Text", enum: "Choice", date: "Date", number: "Number", boolean: "Yes/no" },
    allowed: "Values:",
  },
  planSchemaEdit: {
    edit: "Edit fields",
    name: "Name",
    type: "Type",
    values: "Values, separated by commas",
    add: "Add field",
    remove: "Remove the field {name}",
    unnamed: "without a name",
    problems: {
      name: "Give every field a name.",
      duplicate: "Two fields have the same name.",
      values: "Give a choice field at least one value.",
    },
    message: {
      intro: "Change the output schema's fields like this and update the blueprint to match:",
      add: "- Add the field \"{name}\": {details}",
      change: "- Field \"{name}\": {details}",
      remove: "- Remove the field \"{name}\"",
      renamed: "rename it to \"{name}\"",
      type: "type {type}",
      required: "required",
      optional: "optional",
      values: "values: \"{values}\"",
    },
  },
  specFields: {
    title: "Fields to extract",
    empty: "No fields agreed yet. The wizard proposes them in the chat.",
    allowed: "Allowed values",
    missing: "If the value is missing",
    leftEmpty: "Left empty",
    defaultValue: "Default: {value}",
    noDefault: "No default",
    rule: "Extraction rule",
  },
  extractionProposal: {
    heading: "What information is extracted?",
    headingTicket: "What information is extracted into the ticket?",
    example: "Example",
    missing: "If not mentioned",
    leftEmpty: "Left empty",
    defaultValue: "Default: {value}",
    noDefault: "Left empty",
    approve: "Approve extraction rules",
    approving: "Creating field definitions…",
    approveMessage: "I approve the extraction rules. Create the field definitions from this.",
    requestChanges: "Request changes",
    chip: "Extraction rules",
    requestPrefix: "I want to change the extraction rules:",
    technicalDetails: "Technical definitions",
    technicalFieldId: "Field identifier",
    technicalPrompt: "Extraction prompt (Markdown)",
    technicalSchema: "Field definitions (Python)",
    sendFailed: "The approval did not reach the wizard. Try again.",
  },
  pocRun: "Generate PoC package",
  pocRunHint: "Builds a runnable package from the blueprint: code, settings and instructions.",
  pocRunning: "Generating…",
  pocRerun: "Generate the package again",
  pocRunSandbox: "Run the test",
  pocRunning2: "Running…",
  pocPhasePending: "Waiting to start",
  pocPhaseRunning: "Running",
  pocPhaseSucceeded: "Run succeeded",
  pocPhaseWarnings: "Run finished, check the result",
  pocResultStale: "Result of an earlier package",
  pocPhaseFailed: "Run failed",
  pocPhaseTimeout: "Run stopped at the 10-minute limit",
  pocRunError: "The run could not be started",
  pocRunInterrupted: "Following the run was interrupted",
  pocRunBusy: "The sandbox is busy: as many runs are going as it allows. Try again in a moment.",
  pocRunAgain: "Run the test again",
  pocRefineHint: "If the result is not right, say in the chat what should change. The wizard fixes the package and you can run the test again.",
  pocLogNoBackend: "The PoC package cannot be generated: wizard_api is unavailable.",
  pocIdle: "Not run yet. A test run usually takes about a minute.",
  pocAutoRun: "The test run starts by itself once the package has been checked. It usually takes about a minute.",
  pocAutoRunCheckingWithFiles: "Checking the package. The test run with {files} starts automatically once the check finishes.",
  pocAutoRunQueued: "Test run queued with {files}…",
  pocAutoRunNeedsInput: "Add a test file, and the first test run starts automatically.",
  pocAutoRunNeedsOwnInput: "Ready sample file: {files}. The run does not start automatically on it — add your own test file to run automatically, or press Run the test.",
  pocAutoRunMissingSlots: "Still needed: {missing}. The test run starts automatically once added.",
  pocProgress: {
    queued: "Waiting for a test slot…",
    starting: "Starting the test run…",
    transcribing: "Transcribing the audio file…",
    enhancing: "Cleaning up and refining the transcript…",
    parsing: "Reading the test material…",
    extracting: "Extracting information from the material…",
    validating: "Checking the results against the source…",
    finalizing: "Putting the result together…",
    working: "Processing the test material…",
    logSummary: "Technical log",
  },
  pocResultInputsChanged: "The test material has changed since this run.",
  pocAutoRunHeld: "The test run starts once the wizard has updated the package. You can also run it now.",
  pocAutoRunBusy: "The sandbox is busy. The test run starts by itself once there is room.",
  pocResultFrom: "Material: {files}",
  pocSources: {
    summary: "Sources: {verified}/{total} verified",
    show: "Show sources",
    hide: "Hide sources",
    label: "Where the value is in the material",
    page: "p. {n}",
    more: "Show {n} more",
    verdicts: {
      verified: "In the material word for word",
      check: "Check: the value is not in the quoted text",
      reworded: "Found in the material, worded differently",
      unchecked: "Not checked",
    },
  },
  pocGeneratedTitle: "Generated PoC package",
  pocNotReadyTitle: "The PoC package is not ready — missing:",
  pocDownload: "Download working copy",
  pocNotGenerated:
    "The PoC package has not been generated yet. It appears once the wizard reaches Gate 3.",
  pocLoading: "Loading the PoC package…",
  pocStepPackage: "Package",
  pocStepRun: "Test run",
  pocStepUse: "Try it and take it into use",
  pocSetupShow: "Package and material",
  pocSetupHide: "Hide",
  pocPackageReady: "Ready to run",
  pocPackageHasErrors: "The package has errors",
  pocFilesToggle: "Files in the deployment package ({n})",
  pocWorkOnly: "Only in the working version: {names}",
  pocRunElapsed: "Running · {time}",
  pocRunSandboxHint: "Generate the package first.",
  pocNeedsPackage: "Opens once the package is generated.",
  pocUseReady: "The test run succeeded.",
  pocUseCheck: "The test run left things to check: look at the result, then try the solution on your own cases or run the test again.",
  pocTestPageHint:
    "You need Python 3.11 or newer. Unzip the package, run these commands in its poc folder, then open http://127.0.0.1:8000 in a browser.",
  pocRunLocalReadme: "Unzip the package: its README says how to run the solution.",
  pocTryHereTitle: "Here in the wizard",
  pocRunLocalTitle: "On your own computer",
  pocDownloadHint: "The package with its sample input, to run on your own machine.",
  pocLogLines: "{n} lines",
  pocSuccess: "Success",
  pocFailed: "Failed",
  pocLogStart: "Starting isolated PoC environment…",
  pocLogDeps: "Installing dependencies…",
  pocLogStep: "Running step:",
  pocLogStepOk: "done",
  pocLogValidate: "Validating results…",
  pocLogDone: "PoC complete.",
  pocLogGenerating: "Generating the PoC package from the approved blueprint…",
  pocLogWrote: "Wrote",
  pocLogFailed: "PoC package generation failed.",
  errorGeneric: "Something went wrong on the server. Reference: {trace}",
  errorUnreachable: "The server did not answer. Try again in a moment. Reference: {trace}",
  errorSandboxUnavailable: "The sandbox is not available right now. Reference: {trace}",
  pocLogAgentPackage:
    "The agent already produced a PoC package in this conversation — keeping it as is.",
  pocInputsTitle: "Test data",
  pocInputsNeededTitle: "The solution needs",
  pocInputsReadTitle: "The solution reads",
  pocInputKinds: {
    audio: "Recording",
    document: "Document",
    text: "Text file",
    table: "Table",
    data: "JSON file",
    file: "Input file",
  },
  pocInputSlotReady: "Ready",
  pocInputSlotExampleOnly: "Example only",
  pocInputSlotOptional: "optional",
  pocInputCreateSample: "Create sample file",
  pocInputCreatingSample: "Creating sample…",
  pocInputAudioManualHint: "Add an audio file",
  pocInputsLoadError: "Could not load test files.",
  pocInputsRetry: "Try again",
  pocInputsEmpty: "No files. Add a sample file the solution processes.",
  pocInputUpload: "Add file",
  pocInputUploadTest: "Add test file",
  pocInputUploading: "Adding…",
  pocInputRemove: "Remove",
  pocInputExample: "Wizard's example",
  pocInputExampleHint:
    "The wizard made this example file itself. The test run starts by itself only on your own material.",
  pocInputFailed: "The file could not be added",
  pocUploadNotFound: "The session or PoC package was no longer available. Reload the page and try again.",
  pocUploadNoPackage: "Generate the PoC package first before adding test files.",
  pocUploadSampleNotSupported:
    "An automatic sample file cannot be generated for this input type (such as audio). Upload a file instead.",
  pocUploadRejected: {
    name: "The file's name cannot be used. Rename the file and add it again.",
    empty: "The file is empty.",
    storage: "The file could not be stored in the test data.",
    unreadable: "The file could not be read. Check that it is intact and of the right type.",
    too_many: "The test data already holds as many of your files as it may. Remove one first.",
    other: "The file could not be added to the test data.",
  },
  pocRunInputKind: {
    audio: "an audio file ({list})",
    document: "a document ({list})",
    file: "a file ({list})",
  },
  pocRunInputMissing: "Test input is missing: this solution needs {kind}. Add it in step 2 and run the test again.",
  pocRunInputMissingMore:
    "Test data is still missing {kind} (currently present: {present}). Add the missing file in step 2 and run the test again.",
  pocKeyFileRole: {
    guide: "Guide",
    entrypoint: "Entrypoint",
    config: "Model config",
    prompt: "Model instructions",
    schema: "Output schema",
  },
  pocFileReadOnlyMark: "Read-only",
  pocOpenReadme: "Open README",
  pocBrowseFiles: "Browse package files",
  pocFrontendInclude: "Add a Next.js UI starter to the package",
  pocFrontendIncludeHint:
    "For developers: a frontend folder with an app starter and a brief for a coding agent. Its README says how to start it.",
  pocInputMetadataRemoved:
    "The file's hidden text was removed before it was stored ({parts}). The picture itself is kept.",
  pocDeployable: "Download package for deployment",
  pocOpenCases: "Try the solution on your own cases",
  pocOpenCasesHint: "Nothing to install: each case runs here on your own material, with the roles from the workflow.",
  pocDeployableHint: "The deployment package opens once a test run has succeeded.",
  pocDeployableChanged:
    "The package was changed after the test run that passed. Run the test again to download the deployment package.",
  pocFileOpen: "Open {name}",
  pocFileModeLabel: "File view",
  pocFileViewPreview: "Preview",
  pocFileViewEdit: "Edit",
  pocFileViewSource: "Source",
  pocFileLoading: "Opening the file…",
  pocFileEditorLabel: "Content of {name}",
  pocFileClose: "Close",
  pocFileSave: "Save",
  pocFileSaving: "Saving…",
  pocFileSaved: "Saved",
  pocFileDiscard: "Discard changes",
  pocFileUnsaved: "Unsaved changes are lost if you close the file.",
  pocFileKeepEditing: "Keep editing",
  pocFileDiscardClose: "Close without saving",
  pocFileReadOnly: "Read-only: this file is not changed by hand.",
  pocFileTypeReadOnly: "Read-only: files of this type cannot be edited here.",
  pocFileCodeNeedsOwnKey: "Read-only: the code and config.yaml can be edited here once the test runs use their own key.",
  pocFileNotText: "The file cannot be shown because it is not text.",
  pocFileTooLargeToOpen: "The file is too large to open here (over 256 KB). It is in the package you download.",
  pocFileNotFound: "The file is no longer in the package.",
  pocFileLoadFailed: "The file could not be opened. Try again.",
  pocFileSecrets:
    "Environment files with keys are not kept on the server. Give the keys when you download the deployment package.",
  pocFileTooLargeToSave: "The file is too large to save here (over 256 KB).",
  pocFileConflict:
    "The file has changed since you opened it: the wizard may have rewritten it. Your changes were not saved.",
  pocFileConflictReload: "Open the new version",
  pocFileWizardBusy: "The wizard is still replying and may change the package. Save again when the reply is done.",
  pocFileKeyValue:
    "Key values are not kept on the server: leave {names} empty in .env.example and give the value when you download the deployment package. Your changes were not saved.",
  pocFileSaveFailed: "The file could not be saved. Try again.",
  pocFileRetest: "Saving changes the package: it is checked again, and an earlier test run no longer counts.",
  pocFileReopens: "Saving reopens Gate 3: the package is tested and approved again before it is taken into use.",
  pocEnvTitle: "Environment variables (.env)",
  pocEnvNote:
    "The keys stay on your own machine: they are added to the downloaded package in your browser and are not sent to the server.",
  pocEnvOptional: "optional",
  pocEnvNeeded: "needed",
  pocEnvRest: "Other providers and settings ({n})",
  pocEnvShow: "Show value",
  pocEnvHide: "Hide value",
  pocEnvAdd: "Add a variable",
  pocEnvName: "Variable name",
  pocEnvValue: "Value",
  pocEnvRemove: "Remove variable",
  pocEnvNameInvalid: "A name can have letters, numbers and underscores.",
  pocEnvDownloadFailed: "The package could not be downloaded. Try again.",
  pocCheckRunning: "Checking the package…",
  pocCheckFailed: "The check found problems that would fail the run:",
  pocCheckUnfinished: "The check did not finish",
  pocCheckAgain: "Check the package again",
  pocResultTitle: "Run result",
  pocResultNone: "The run succeeded but wrote no output files to output/.",
  pocResultChecksOk: "Grounding check passed",
  pocResultChecksBad: "Grounding check: possible invented values",
  pocResultChecksThese: "Check these values against the source before you use the result.",
  pocResultChecksResult: "Check the result against the source before you use it.",
  pocResultShowRaw: "Show raw",
  pocResultOpenCases: "Open the case view",
  pocResultRecord: "Record",
  pocResultDocument: "Document",
  pocResultTranscript: "Transcript",
  pocResultFiles: "Output files",
  pocResultSkipped: "{name} ({size}) is too large to download here.",
  pocResultLog: "Run log",
  approving: "Approving…",
  gate1ChecklistTitle: "Gathered requirements",
  gate1Answered: "points answered",
  pointAnswered: "Answered",
  pointOpen: "Not answered",
  bcNotKnown: "Not known yet",
  gateApprovedWake: "Gate {n} approved in the panel, continue.",
  noticeAgentBusy: "The wizard is still working on this step. Wait for its reply in the chat, then try again.",
  noticeGateNotReady: "This gate cannot be approved yet: the wizard has not produced what the gate reviews. Continue in the chat until the wizard presents the result.",
  noticeGateMoved: "The session had already moved on in another window, so your decision was not saved. This is where the session stands now.",
  noticePackageChanged:
    "The PoC package changed after the last successful test run, so the approval was not saved. Run the test again, then approve.",
  noticePackageChangedAction: "Go to the test run",
  bcTitle: "Business context",
  bcCurrentProcess: "Current process",
  bcExpectedValue: "Expected value",
  bcKnowledgeProcesses: "Knowledge processes",
  bcPainPoints: "Pain points",
  bcUsers: "Users",
  bcReviewers: "Reviewers",
  bcDomain: "Domain",
  bcKnowledgeProcessLabels: {
    knowledge_capture: "capturing knowledge",
    knowledge_access: "finding knowledge",
    knowledge_synthesis: "combining knowledge",
  },
  bcKnowledgeProcessHelp: {
    knowledge_capture: "The needed information is picked out of documents, recordings and messages.",
    knowledge_access: "Answers are found in the organisation's own documents and databases.",
    knowledge_synthesis: "A new document, such as a report or a proposal, is written from several sources.",
  },
  changeChoice: {
    knowledgeLegend: "Which of these apply?",
    knowledgeMessage: "The right knowledge processes: {choice}",
    knowledgeSent: {
      knowledge_capture: "capturing knowledge (knowledge capture)",
      knowledge_access: "finding knowledge (knowledge access)",
      knowledge_synthesis: "combining knowledge (knowledge synthesis)",
    },
    knowledgeOther: "Something else, or a detail",
    assumptionLegend: "Does the assumption hold?",
    holds: "It holds",
    holdsMessage: "The assumption holds. Mark it confirmed.",
    holdsNot: "It does not hold",
    holdsNotMessage: "The assumption does not hold.",
  },
  gate1ReviewEmpty: "The wizard has not recorded anything to review yet. Continue in the chat.",
  gate1MissingContext: "Approval still needs these. Write them here, or mark what you do not know.",
  asmTitle: "Open assumptions",
  asmIntro:
    "The wizard recorded these because information was missing. Review them before approving.",
  asmImpact: "Affects: {impact}",
  asmImpactLabels: {
    component_selection: "component selection",
    workflow_design: "workflow design",
    security_constraint: "security requirements",
    schema: "data structure",
    data_structure: "data structure",
    requirements: "requirements",
    workflow: "workflow",
    low: "minor",
    medium: "moderate",
    high: "major",
  },
  asmUnconfirmed: "Unconfirmed",
  asmConfirmed: "Confirmed",
  gatheringCollecting: "Collecting requirements",
  gatheringPrompt:
    "Tell the wizard in the chat what you want to solve. It asks follow-up questions and fills in the list below from your answers. When the list is complete, you move on to the Gate 1 review.",
  solutionDoneTitle: "The solution is done",
  solutionDone: "The package has no input data or run results.",
  solutionDoneWarnings: "The last test run had things to check.",
  solutionDoneDownload: "Download package for deployment",
  solutionDoneNoRun: "The package opens on the PoC tab once a sandbox run has succeeded.",
  solutionDoneTry: "Try the solution on your own cases",
  phasesTitle: "Steps",
  saved: "Saved",
  gateWaiting: "Gate awaiting approval",
  skipToContent: "Skip to main content",
  sessionNameLabel: "Session name",
  chatInputLabel: "Message to the wizard",
  hideChat: "Hide chat",
  chatQuestions: {
    open: "Answer the questions one by one ({count})",
    title: "Answer here",
    send: "Send answers",
    close: "Close",
    placeholder: "Answer",
    placeholderOther: "Or write your own answer",
    skipButton: "Skip",
    skipped: "Skipped",
    skipHint: "Empty ones are sent as skipped.",
    failed: "Your answers were not sent, and they are kept here.",
    intro: "My answers to your questions (questions quoted):",
    line: "{n}. \"{question}\": {answer}",
    skip: "skip",
  },
  showChat: "Show chat",
  chatResize: "Resize the chat",
  chatWiden: "Widen chat",
  chatNarrow: "Narrow chat",
  phaseOf: "Step {n}/{total}",
  wsTabHints: {
    flow: "The solution's process as a diagram",
    json: "The solution's steps and their settings",
    poc: "Test the solution on sample data",
  },
  wsAiMark: "The solution, the diagram and the package are generated by AI. Check them before use.",
  phaseProgressNav: "Wizard steps",
  streamFailed: "Failed to stream the response.",
  chatThinking: "The wizard is thinking…",
  chatStarting: "The wizard is starting up. This takes a moment.",
  chatActivity: {
    write: "Writing a file",
    writeFile: "Writing {file}",
    read: "Reading a file",
    readFile: "Reading {file}",
    run: "Running a check",
    search: "Looking something up",
    work: "Working on the answer",
    elapsed: "{s} s",
    steps: "What the wizard did ({n})",
    files: {
      "use_case.blueprint.json": "the solution plan",
      "blueprint.json": "the solution plan",
      "output_schema.py": "the fields to extract",
      "output_schema_requirements.json": "the fields to extract",
      "extraction_requirements.md": "the extraction instructions",
      "workflow.bpmn": "the workflow diagram",
      "workflow.mmd": "the workflow diagram",
      "run_poc.py": "the test program",
      "config.yaml": "the test settings",
    },
    diagram: "Diagram",
    diagramSteps: "Diagram, steps in order: {steps}",
    diagramDrawing: "Drawing the diagram…",
    diagramExpand: "Enlarge",
    diagramClose: "Close",
    components: {
      line: "Takes: {inputs}. Produces: {outputs}.",
      docs: "Documentation",
      artifacts: {
        answer: "answer",
        answer_with_citations: "answer with citations",
        audio: "audio",
        classification: "classification",
        classification_result: "classification",
        document: "document",
        document_collection: "document collection",
        docx: "Word file",
        embeddings: "embeddings",
        enhanced_transcript: "enhanced transcript",
        evaluation_report: "evaluation report",
        html: "HTML",
        image: "image",
        judgement: "judgement",
        normalized_evidence: "normalized source material",
        paged_text: "text by page",
        parsed_text: "parsed text",
        pdf: "PDF",
        retrieved_chunks: "retrieved passages",
        structured_json: "structured data",
        tabular: "tabular data",
        text: "text",
        text_chunks: "text passages",
        transcript: "transcript",
        url: "web address",
        validation_report: "validation report",
        vector_index: "vector index",
        video: "video",
        word_document: "Word file",
      },
    },
    panel: {
      gatePlaceholder: "What should change at Gate {n}?",
      referenceRemove: "Remove reference",
      stop: "Stop",
      stopping: "Stopping…",
      stopped: "Stopped",
      background: "Your background",
      nonTechnical: "Not technical",
      nonTechnicalText: BACKGROUND_SENTENCES.en.nonTechnical,
      technical: "Technical",
      technicalText: BACKGROUND_SENTENCES.en.technical,
      nonTechnicalHint: "The wizard asks in plain language and suggests defaults for the technical parts.",
      technicalHint: "The wizard uses technical terms and asks about technical choices directly.",
      pace: "How much to ask",
      quick: "Quick",
      quickText: PACE_SENTENCES.en.quick,
      thorough: "Thorough",
      thoroughText: PACE_SENTENCES.en.thorough,
      quickHint: "Asks only what it must, in one round if it can, and assumes the rest.",
      thoroughHint: "Asks what it needs to get the details right.",
      start: {
        title: "What do you want to solve?",
        lede: "Describe the problem. The wizard asks the rest.",
        placeholder:
          "Describe how the work is done today, the material it uses and the result you want…",
        examples: "Examples",
        exampleList: [
          {
            title: "Voice to tickets",
            prompt:
              "Field technicians report faults as voice messages. We want to turn them into structured maintenance tickets.",
          },
          {
            title: "Invoice fields",
            prompt: "We want to extract the key fields from our suppliers' PDF invoices.",
          },
          {
            title: "Policy Q&A",
            prompt: "We want an assistant that answers questions from our internal policy documents.",
          },
          {
            title: "Multi-source report",
            prompt:
              "We want to put together a multi-section report from documents, transcripts and data files.",
          },
        ],
      },
      gateApproved: "Gate {n} approved",
      languageOffer: {
        fi: { label: "Vaihda suomeksi", message: "Jatka suomeksi." },
        en: { label: "Switch to English", message: "Continue in English." },
      },
    },
  },
  chatBusy:
    "The wizard is still finishing the previous reply — please wait a moment and resend.",
  chatErrors: {
    tooLong: "The message is too long. Shorten it or upload the material on the PoC tab.",
    capacity: "The wizard is busy with other sessions right now. Please try again in a minute.",
    agentBusy:
      "You already have as many wizard sessions working as allowed. Wait for one of them to reply, then try again.",
    rateLimited: "You are sending messages faster than the wizard allows. Wait a moment and resend.",
    turnLimit:
      "The wizard stopped after the most steps one message may take. Send “continue” to let it go on.",
    usageSession:
      "This session has reached its usage limit. Its work is kept: you can still read it and download the package. Continue in a new session.",
    usageUser: "Your account has reached its usage limit. Ask the administrator for a new account.",
    usageDeployment: "The wizard has reached its usage limit for this month. Contact the administrator.",
  },

  phases: [
    "Session start",
    "Requirements gathering",
    "Specification",
    "Gate 1: requirements",
    "Schema design",
    "Component selection",
    "Blueprint assembly",
    "Visual workflow (BPMN)",
    "Gate 2: solution design",
    "PoC",
    "Gate 3: test run",
    "Documentation",
    "Gate 4: handover",
  ],
  gates: {
    locked: "Locked",
    pending: "Awaiting approval",
    approved: "Approved",
    rejected: "Rejected",
  },
  loginErrors: {
    credentials: "Wrong email or password.",
    unavailable: "Signing in is not available right now.",
    signup: "Sign-up failed.",
    pending:
      "Your account does not have access to the wizard now. Access opens once the email address is confirmed and the GAIK demo's administrators have approved the account. Any sessions you have are kept.",
  },
  loginMessages: {
    "signed-up":
      "Signed up. Check your email for a confirmation link if email confirmation is on.",
  },
};

const DICTS: Record<Locale, Dict> = { fi, en };

/** The dictionary of `locale`, for code that runs outside a request (no cookie to read). */
export function dictionary(locale: Locale = DEFAULT_LOCALE): Dict {
  return DICTS[locale];
}

export async function getLocale(): Promise<Locale> {
  const c = await cookies();
  const v = c.get(LOCALE_COOKIE)?.value;
  return v === "en" || v === "fi" ? v : DEFAULT_LOCALE;
}

export async function getI18n(): Promise<{ locale: Locale; t: Dict }> {
  const locale = await getLocale();
  return { locale, t: DICTS[locale] };
}
