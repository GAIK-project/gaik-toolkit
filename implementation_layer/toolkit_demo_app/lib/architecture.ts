/**
 * The parts of a full installation of the Solution Configuration Wizard with its
 * monitoring, for the diagram on /architecture. It describes the software, not
 * any installation of it: no addresses, environments or settings of one.
 */

export type ZoneId = "people" | "wizard" | "monitoring" | "outside";

export interface Zone {
  id: ZoneId;
  name: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface Part {
  id: string;
  zone: ZoneId;
  name: string;
  /** The program, or what the part is, under its name in the diagram. */
  sub: string;
  x: number;
  y: number;
  what: string;
  protection: string;
}

export interface Link {
  id: string;
  from: string;
  to: string;
  points: [number, number][];
}

export interface Flow {
  id: string;
  name: string;
  intro: string;
  steps: { link: string; text: string }[];
}

export const PART_WIDTH = 130;
export const PART_HEIGHT = 50;
export const VIEW = { width: 1090, height: 610 };

export const zones: Zone[] = [
  { id: "people", name: "People", x: 5, y: 20, width: 160, height: 575 },
  { id: "wizard", name: "Wizard", x: 190, y: 20, width: 680, height: 330 },
  {
    id: "monitoring",
    name: "Monitoring (optional)",
    x: 190,
    y: 385,
    width: 680,
    height: 210,
  },
  {
    id: "outside",
    name: "Outside or your own",
    x: 910,
    y: 20,
    width: 170,
    height: 330,
  },
];

export const parts: Part[] = [
  {
    id: "user",
    zone: "people",
    name: "User",
    sub: "Browser",
    x: 20,
    y: 70,
    what: "Describes a business problem, answers the wizard's questions and approves the work at four gates.",
    protection:
      "Sees only their own sessions, and can download or delete them.",
  },
  {
    id: "operator",
    zone: "people",
    name: "Operator",
    sub: "Browser",
    x: 20,
    y: 495,
    what: "Follows the dashboards and alerts, and keeps the installation up to date.",
    protection: "Signs in with an account that has a monitoring role.",
  },
  {
    id: "signin",
    zone: "wizard",
    name: "Sign-in proxy",
    sub: "oauth2-proxy",
    x: 210,
    y: 70,
    what: "Stands in front of the wizard and sends everyone who is not signed in to Keycloak.",
    protection: "Lets through only members of the wizard's user group.",
  },
  {
    id: "keycloak",
    zone: "wizard",
    name: "Accounts",
    sub: "Keycloak",
    x: 210,
    y: 180,
    what: "Holds the accounts and roles. The wizard, Grafana and MLflow use the same sign-in.",
    protection:
      "Can ask everyone for a second factor. Its set-up script turns that on.",
  },
  {
    id: "web",
    zone: "wizard",
    name: "Web app",
    sub: "Next.js",
    x: 380,
    y: 70,
    what: "The pages the user sees: the conversation, the blueprint, the diagrams and the test runs.",
    protection:
      "Checks the user's sign-in itself too, and is the only way from a browser to the API.",
  },
  {
    id: "api",
    zone: "wizard",
    name: "API",
    sub: "FastAPI",
    x: 550,
    y: 70,
    what: "Keeps the sessions, the approvals and the versions of the blueprint, and starts the agents and the test runs.",
    protection:
      "Checks who owns a session on each call. Counts the cost of the conversations and stops at the limits.",
  },
  {
    id: "storage",
    zone: "wizard",
    name: "Storage",
    sub: "Postgres and files",
    x: 720,
    y: 70,
    what: "Conversations, blueprints, uploaded files, packages and results.",
    protection:
      "Conversations and blueprints are encrypted once the installation has set its key. The files need an encrypted disk.",
  },
  {
    id: "checks",
    zone: "wizard",
    name: "File checks",
    sub: "Type, malware",
    x: 720,
    y: 140,
    what: "Every uploaded file is checked before it is stored. The API looks at the file's type and refuses macros and scripts, and a scanner looks for malware.",
    protection:
      "The installation adds the malware scanner, and the content check if it uses one.",
  },
  {
    id: "agent",
    zone: "wizard",
    name: "Agent",
    sub: "One per session",
    x: 550,
    y: 210,
    what: "Leads the conversation, selects the GAIK components and writes the blueprint and the proof of concept.",
    protection:
      "In a container of its own it has only its own session's files, and it ends with the session. The installation chooses this setting.",
  },
  {
    id: "egress",
    zone: "wizard",
    name: "Egress proxy",
    sub: "List of hosts",
    x: 720,
    y: 210,
    what: "The agent's only way out of the installation.",
    protection:
      "Opens connections only to the hosts on the installation's list.",
  },
  {
    id: "test",
    zone: "wizard",
    name: "Test run",
    sub: "One-off job",
    x: 550,
    y: 280,
    what: "Runs the proof of concept with the user's own sample files, and returns the result.",
    protection:
      "Has limits for time, memory and processor, no administrator rights and no shared storage. Needs Kubernetes.",
  },
  {
    id: "model",
    zone: "outside",
    name: "Language model",
    sub: "Cloud or your own",
    x: 930,
    y: 210,
    what: "Answers the agent and the test runs. It can be a cloud service or a server in your own network.",
    protection:
      "With a cloud service, what users write leaves the installation under your agreement with the provider.",
  },
  {
    id: "content",
    zone: "outside",
    name: "Content check",
    sub: "Outside service",
    x: 930,
    y: 140,
    what: "Looks for hate, sexual content, violence and self-harm in images and documents. A file it refuses is not stored.",
    protection:
      "The files are sent to this service, so the installation agrees on the data processing with its provider. It is off until the installation sets it up.",
  },
  {
    id: "collector",
    zone: "monitoring",
    name: "Collector",
    sub: "OpenTelemetry",
    x: 550,
    y: 465,
    what: "Receives what happened from the wizard and from other applications that use GAIK, and passes it on.",
    protection:
      "Replaces user and session ids with pseudonyms before anything is stored.",
  },
  {
    id: "mlflow",
    zone: "monitoring",
    name: "Runs",
    sub: "MLflow",
    x: 380,
    y: 405,
    what: "Each run step by step: the model calls, their tokens, cost and duration.",
    protection:
      "The text of a conversation is stored only if the installation has turned that on and the user allows it.",
  },
  {
    id: "prometheus",
    zone: "monitoring",
    name: "Metrics",
    sub: "Prometheus",
    x: 380,
    y: 465,
    what: "Numbers over time, such as use, errors and response times, and the rules for alerts.",
    protection: "Holds numbers only, no text from users.",
  },
  {
    id: "alerts",
    zone: "monitoring",
    name: "Alerts",
    sub: "Alertmanager",
    x: 210,
    y: 435,
    what: "Groups the alerts that the rules raise and sends them on.",
    protection:
      "The installation names who receives them. An alert tells what is wrong, not what users wrote.",
  },
  {
    id: "logs",
    zone: "monitoring",
    name: "Logs and audit",
    sub: "Postgres",
    x: 380,
    y: 525,
    what: "Log records, and an audit trail of who did what and when.",
    protection:
      "The audit trail holds a pseudonym and no content. Old records are removed on a schedule.",
  },
  {
    id: "grafana",
    zone: "monitoring",
    name: "Dashboards",
    sub: "Grafana",
    x: 210,
    y: 525,
    what: "Shows the metrics, the logs and the alerts in one place.",
    protection: "Behind the same sign-in as the wizard, with roles of its own.",
  },
];

export const links: Link[] = [
  {
    id: "user-signin",
    from: "user",
    to: "signin",
    points: [
      [150, 95],
      [210, 95],
    ],
  },
  {
    id: "signin-keycloak",
    from: "signin",
    to: "keycloak",
    points: [
      [275, 120],
      [275, 180],
    ],
  },
  {
    id: "signin-web",
    from: "signin",
    to: "web",
    points: [
      [340, 95],
      [380, 95],
    ],
  },
  {
    id: "web-api",
    from: "web",
    to: "api",
    points: [
      [510, 90],
      [550, 90],
    ],
  },
  {
    id: "api-storage",
    from: "api",
    to: "storage",
    points: [
      [680, 90],
      [720, 90],
    ],
  },
  {
    id: "api-checks",
    from: "api",
    to: "checks",
    points: [
      [680, 106],
      [700, 106],
      [700, 165],
      [720, 165],
    ],
  },
  {
    id: "checks-content",
    from: "checks",
    to: "content",
    points: [
      [850, 165],
      [930, 165],
    ],
  },
  {
    id: "api-agent",
    from: "api",
    to: "agent",
    points: [
      [615, 120],
      [615, 210],
    ],
  },
  {
    id: "agent-egress",
    from: "agent",
    to: "egress",
    points: [
      [680, 235],
      [720, 235],
    ],
  },
  {
    id: "egress-model",
    from: "egress",
    to: "model",
    points: [
      [850, 235],
      [930, 235],
    ],
  },
  {
    id: "api-test",
    from: "api",
    to: "test",
    points: [
      [550, 102],
      [538, 102],
      [538, 305],
      [550, 305],
    ],
  },
  {
    id: "test-model",
    from: "test",
    to: "model",
    points: [
      [680, 305],
      [995, 305],
      [995, 260],
    ],
  },
  {
    id: "api-collector",
    from: "api",
    to: "collector",
    points: [
      [550, 112],
      [524, 112],
      [524, 367],
      [615, 367],
      [615, 465],
    ],
  },
  {
    id: "test-collector",
    from: "test",
    to: "collector",
    points: [
      [650, 330],
      [650, 465],
    ],
  },
  {
    id: "collector-mlflow",
    from: "collector",
    to: "mlflow",
    points: [
      [550, 480],
      [530, 480],
      [530, 430],
      [510, 430],
    ],
  },
  {
    id: "collector-prometheus",
    from: "collector",
    to: "prometheus",
    points: [
      [550, 490],
      [510, 490],
    ],
  },
  {
    id: "collector-logs",
    from: "collector",
    to: "logs",
    points: [
      [550, 500],
      [530, 500],
      [530, 550],
      [510, 550],
    ],
  },
  {
    id: "prometheus-alerts",
    from: "prometheus",
    to: "alerts",
    points: [
      [380, 475],
      [360, 475],
      [360, 460],
      [340, 460],
    ],
  },
  {
    id: "alerts-operator",
    from: "alerts",
    to: "operator",
    points: [
      [210, 460],
      [120, 460],
      [120, 495],
    ],
  },
  {
    id: "grafana-prometheus",
    from: "grafana",
    to: "prometheus",
    points: [
      [340, 540],
      [360, 540],
      [360, 500],
      [380, 500],
    ],
  },
  {
    id: "grafana-logs",
    from: "grafana",
    to: "logs",
    points: [
      [340, 560],
      [380, 560],
    ],
  },
  {
    id: "operator-grafana",
    from: "operator",
    to: "grafana",
    points: [
      [150, 535],
      [210, 535],
    ],
  },
  {
    id: "operator-mlflow",
    from: "operator",
    to: "mlflow",
    points: [
      [85, 495],
      [85, 422],
      [380, 422],
    ],
  },
];

export const flows: Flow[] = [
  {
    id: "build",
    name: "From idea to tested package",
    intro: "What happens when a user describes a problem and tries the result.",
    steps: [
      {
        link: "web-api",
        text: "The user's message or file goes from the web app to the API.",
      },
      { link: "api-checks", text: "A file is checked before it is stored." },
      {
        link: "checks-content",
        text: "If the installation uses a content check, the file goes to that service first.",
      },
      {
        link: "api-storage",
        text: "The API stores the conversation and each version of the blueprint.",
      },
      {
        link: "api-agent",
        text: "The session's agent works out the next question, the blueprint or the code.",
      },
      {
        link: "agent-egress",
        text: "The agent's calls leave only through the proxy.",
      },
      { link: "egress-model", text: "The language model answers the agent." },
      {
        link: "api-test",
        text: "When the user starts a test, the package runs in a job of its own.",
      },
      {
        link: "test-model",
        text: "The package can call a model too, and the user reviews the result.",
      },
    ],
  },
  {
    id: "signin",
    name: "Sign-in",
    intro: "How a user gets in, and how each request is tied to that user.",
    steps: [
      { link: "user-signin", text: "The browser opens the wizard's address." },
      {
        link: "signin-keycloak",
        text: "Keycloak signs the user in and tells their groups.",
      },
      {
        link: "signin-web",
        text: "A member of the user group gets to the web app, which checks the sign-in again.",
      },
      {
        link: "web-api",
        text: "The API can check the user's sign-in too, and opens only that user's sessions.",
      },
    ],
  },
  {
    id: "monitoring",
    name: "Monitoring",
    intro: "How an operator sees what the installation is doing.",
    steps: [
      {
        link: "api-collector",
        text: "The wizard sends what happened, how long it took and what it cost.",
      },
      {
        link: "test-collector",
        text: "A test run can report its own model calls, if the installation has turned that on.",
      },
      { link: "collector-mlflow", text: "Each run goes to MLflow." },
      {
        link: "collector-prometheus",
        text: "Numbers go to Prometheus, which checks them against the alert rules.",
      },
      {
        link: "prometheus-alerts",
        text: "When a rule is broken, the alert goes to Alertmanager.",
      },
      {
        link: "alerts-operator",
        text: "It tells the receivers the installation has named.",
      },
      {
        link: "collector-logs",
        text: "Logs and the audit trail go to a database of their own.",
      },
      {
        link: "grafana-prometheus",
        text: "Grafana reads the metrics.",
      },
      {
        link: "grafana-logs",
        text: "It reads the logs and the audit trail as well.",
      },
      {
        link: "operator-grafana",
        text: "The operator sees them on dashboards.",
      },
      {
        link: "operator-mlflow",
        text: "To look closer, the operator opens a single run in MLflow.",
      },
    ],
  },
];

export const partById = new Map(parts.map((part) => [part.id, part]));
export const linkById = new Map(links.map((link) => [link.id, link]));
