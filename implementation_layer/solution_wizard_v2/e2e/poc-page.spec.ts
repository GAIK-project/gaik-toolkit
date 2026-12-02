import { test, expect, type Page } from "@playwright/test";
import { spawn, type ChildProcess } from "node:child_process";
import { cpSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";

/**
 * The PoC package's own page (solution_wizard/templates/poc/_common): its three
 * views (extraction with the original beside the record, synthesis with its
 * conflicts and gaps, access), served by the package's app.py with a stand-in run_poc.py
 * (e2e/fixtures/poc-page). The page is the same in every package that has one,
 * so it is tested here once rather than in each Gate 3 run.
 */

const COMMON = path.resolve(__dirname, "../../solution_wizard/templates/poc/_common");
const FIXTURES = path.resolve(__dirname, "fixtures/poc-page");
const INVOICE = path.join(FIXTURES, "invoice.pdf");
const PYTHON = process.env.PYTHON ?? "python";

type Served = { url: string; dir: string; process: ChildProcess };

function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      const port = typeof address === "object" && address ? address.port : 0;
      server.close(() => resolve(port));
    });
  });
}

async function startPackage(
  view: "extraction" | "synthesis" | "synthesis-sample" | "access" | "access-plain",
  description: string,
): Promise<Served> {
  const dir = mkdtempSync(path.join(tmpdir(), "poc-page-e2e-"));
  copyFileSync(path.join(COMMON, "app.py.tmpl"), path.join(dir, "app.py"));
  cpSync(path.join(COMMON, "ui"), path.join(dir, "ui"), { recursive: true });
  copyFileSync(path.join(FIXTURES, description), path.join(dir, "ui", "solution.json"));
  copyFileSync(path.join(FIXTURES, "run_poc.py"), path.join(dir, "run_poc.py"));
  writeFileSync(path.join(dir, "view.txt"), view);
  const port = await freePort();
  const child = spawn(PYTHON, ["app.py", "--port", String(port)], { cwd: dir, stdio: "ignore" });
  const url = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 30_000;
  for (;;) {
    try {
      const response = await fetch(`${url}/api/solution`);
      if (response.ok) break;
    } catch {
      // not listening yet
    }
    if (Date.now() > deadline) throw new Error("the PoC page did not start");
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  return { url, dir, process: child };
}

async function stopPackage(served: Served | undefined) {
  if (!served) return;
  const exited = new Promise((resolve) => served.process.once("exit", resolve));
  served.process.kill();
  await Promise.race([exited, new Promise((resolve) => setTimeout(resolve, 5_000))]);
  // Windows lets go of the folder a moment after the server's exit.
  rmSync(served.dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
}

async function runWith(page: Page, files: string[]) {
  if (files.length) await page.setInputFiles("#files", files);
  await page.locator("#run").click();
  await expect(page.locator("#result")).toBeVisible();
  await expect(page.locator("#run")).toBeEnabled();
}

async function noSideScroll(page: Page) {
  await page.setViewportSize({ width: 375, height: 800 });
  const sideways = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(sideways).toBeLessThanOrEqual(0);
}

test.describe("PoC page: extraction", () => {
  let served: Served;
  test.beforeEach(async () => {
    served = await startPackage("extraction", "extraction.json");
  });
  test.afterEach(async () => stopPackage(served));

  test("extraction view shows the record beside the original and each value's source", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(served.url);
    await runWith(page, [INVOICE]);

    const preview = page.locator("#preview");
    await expect(preview).toBeVisible();
    await expect(preview).toHaveAttribute("src", /^\/api\/runs\/[0-9a-f]{16}\/inputs\/invoice\.pdf$/);
    const row = page.locator(".frow", { hasText: "Invoice number" });
    await expect(row).toContainText("LCS-7781");
    await expect(row).toContainText("p. 1");
  });

  test("hidden fields stay hidden and labels apply", async ({ page }) => {
    await page.goto(served.url);
    await runWith(page, [INVOICE]);

    await expect(page.locator("#result-body")).toContainText("Payment due");
    await expect(page.locator("#result-body")).not.toContainText("Reference");
    await expect(page.locator("#result-body")).not.toContainText("77810");
  });

  test("a batch does not show an unrelated original beside its record", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(served.url);
    await page.setInputFiles("#files", [
      { name: "z.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-other") },
      { name: "invoice.pdf", mimeType: "application/pdf", buffer: readFileSync(INVOICE) },
    ]);
    await runWith(page, []);

    await expect(page.locator("#result-body")).toContainText("LCS-7781");
    await expect(page.locator("#preview")).toBeHidden();
    await expect(page.locator("#preview")).not.toHaveAttribute("src");
    await page.screenshot({ path: testInfo.outputPath("batch-desktop.png"), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator("#preview")).toBeHidden();
    await page.screenshot({ path: testInfo.outputPath("batch-mobile.png"), fullPage: true });
  });

  test("a list field keeps its label beside the original", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(served.url);
    await runWith(page, [INVOICE]);

    await expect(page.locator("#preview")).toBeVisible();
    const label = page.locator(".frow dt", { hasText: "Line items" });
    await expect(label).toBeVisible();
    // Both boxes are read in one frame: the page may still scroll after the run, and
    // two separate measurements could straddle a scroll step (review of #401).
    const row = page.locator(".frow", { hasText: "Line items" });
    const boxes = await row.evaluate((el) => {
      const dt = el.querySelector("dt")!.getBoundingClientRect();
      const dd = el.querySelector("dd.value")!.getBoundingClientRect();
      return { labelWidth: dt.width, labelTop: dt.top, tableTop: dd.top };
    });
    expect(boxes.labelWidth).toBeGreaterThan(40);
    // The label sits above its table, not squeezed beside it.
    expect(boxes.tableTop).toBeGreaterThan(boxes.labelTop);
  });

  test("a pending-decision file is listed for download, with no controls on the page", async ({ page }) => {
    await page.goto(served.url);
    await runWith(page, [INVOICE]);
    await expect(page.locator("#outputs")).toContainText("LCS-7781_pending_decision.json");
    await expect(page.locator("#result").getByRole("button")).toHaveCount(0);
  });

  test("the extraction view has no horizontal scroll at 375px", async ({ page }) => {
    await page.goto(served.url);
    await runWith(page, [INVOICE]);
    await noSideScroll(page);
  });
});

test.describe("PoC page: extraction with a lookup file beside the document", () => {
  let served: Served;
  test.beforeEach(async () => {
    served = await startPackage("extraction", "extraction-lookup.json");
  });
  test.afterEach(async () => stopPackage(served));

  const csv = (name: string) => ({ name, mimeType: "text/csv", buffer: Buffer.from("id,name") });

  test("a second document replaces the first, as the run reads one; lookups are kept", async ({ page }) => {
    await page.goto(served.url);
    await page.setInputFiles("#files", [csv("suppliers.csv"), { name: "a.pdf", mimeType: "application/pdf", buffer: readFileSync(INVOICE) }]);
    await page.setInputFiles("#files", [INVOICE]);
    await page.setInputFiles("#files", [csv("more.csv")]);

    await expect(page.locator("#picked .name")).toHaveText(["suppliers.csv", "invoice.pdf", "more.csv"]);
  });

  test("two inputs of the same file type keep a file each", async ({ page }) => {
    const description = path.join(served.dir, "ui", "solution.json");
    const solution = JSON.parse(readFileSync(description, "utf-8"));
    solution.inputs = ["Invoice", "Contract"].map((label) => ({
      kind: "document", label, extensions: [".pdf"], multiple: false,
    }));
    writeFileSync(description, JSON.stringify(solution));
    await page.goto(served.url);
    await page.setInputFiles("#files", [INVOICE]);
    await page.setInputFiles("#files", [
      { name: "contract.pdf", mimeType: "application/pdf", buffer: readFileSync(INVOICE) },
    ]);

    await expect(page.locator("#picked .name")).toHaveText(["invoice.pdf", "contract.pdf"]);
  });

  test("an input that does not say it takes one keeps several", async ({ page }) => {
    const description = path.join(served.dir, "ui", "solution.json");
    const solution = JSON.parse(readFileSync(description, "utf-8"));
    for (const input of solution.inputs) delete input.multiple;
    writeFileSync(description, JSON.stringify(solution));
    await page.goto(served.url);
    await page.setInputFiles("#files", [INVOICE]);
    await page.setInputFiles("#files", [
      { name: "second.pdf", mimeType: "application/pdf", buffer: readFileSync(INVOICE) },
    ]);

    await expect(page.locator("#picked .name")).toHaveText(["invoice.pdf", "second.pdf"]);
  });

  test("a lookup file alone is not run; beside the document, the original is shown", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(served.url);
    await page.setInputFiles("#files", [csv("suppliers.csv")]);
    await page.locator("#run").click();
    await expect(page.locator("#form-error")).toContainText("a table or data file alone is not enough");
    await expect(page.locator("#result")).toBeHidden();

    await runWith(page, [INVOICE]);
    await expect(page.locator("#preview")).toHaveAttribute("src", /\/inputs\/invoice\.pdf$/);
  });
});

test.describe("PoC page: synthesis", () => {
  let served: Served;
  test.beforeEach(async () => {
    served = await startPackage("synthesis", "synthesis.json");
  });
  test.afterEach(async () => stopPackage(served));

  test("synthesis view shows the report as text and offers the downloads", async ({ page }) => {
    await page.goto(served.url);
    await runWith(page, [INVOICE]);

    const report = page.locator(".report");
    await expect(report.getByRole("heading", { name: "Summary" })).toBeVisible();
    await expect(report.getByRole("heading", { name: "Details" })).toBeVisible();
    await expect(report).toContainText('<img src=x onerror="window.__poc_xss=1">');
    expect(await page.evaluate(() => (window as unknown as { __poc_xss?: number }).__poc_xss)).toBeUndefined();
    await expect(page.locator(".sources")).toContainText("Leave policy");
    await expect(page.locator(".sources")).toContainText("policy-leave.pdf, p. 2");
    await expect(page.locator(".downloads").getByRole("link", { name: /report\.docx/ })).toBeVisible();
    await noSideScroll(page);
  });

  test("conflicts and gaps in the report stand out", async ({ page }) => {
    await page.goto(served.url);
    await runWith(page, [INVOICE]);

    const report = page.locator(".report");
    await expect(report.locator(".flag.conflict")).toContainText(
      "Unresolved: the leave policy says 25 days, the handbook 20 days.",
    );
    await expect(report.locator(".flag.gap")).toContainText("(missing: approval route)");
    // A plain line is not flagged.
    await expect(report.locator(".flag")).toHaveCount(2);
  });
});

test.describe("PoC page: synthesis with a sample report among the files", () => {
  let served: Served;
  test.beforeEach(async () => {
    served = await startPackage("synthesis-sample", "synthesis.json");
  });
  test.afterEach(async () => stopPackage(served));

  test("the report view shows the run's report.md, not a sample report", async ({ page }) => {
    await page.goto(served.url);
    await runWith(page, [INVOICE]);

    const report = page.locator(".report");
    await expect(report.getByRole("heading", { name: "Findings" })).toBeVisible();
    await expect(report).not.toContainText("sample report");
  });

  test("a conflict marked inside a line or a list item stands out", async ({ page }) => {
    await page.goto(served.url);
    await runWith(page, [INVOICE]);

    const conflicts = page.locator(".report .flag.conflict");
    await expect(conflicts).toHaveCount(2);
    await expect(conflicts.nth(0)).toContainText("Unresolved: the policy says 25 days");
    await expect(conflicts.nth(1)).toContainText("Unresolved: the policy names HR");
  });
});

test.describe("PoC page: access", () => {
  let served: Served;
  test.beforeEach(async () => {
    served = await startPackage("access", "access.json");
  });
  test.afterEach(async () => stopPackage(served));

  test("access view keeps the conversation and shows citations", async ({ page }) => {
    await page.goto(served.url);
    await page.setInputFiles("#files", [INVOICE]);
    await page.locator("#question").fill("How many days of leave?");
    await page.locator("#run").click();
    await expect(page.locator(".qa")).toHaveCount(1);

    // The second question works on the same documents without adding them again.
    await expect(page.locator("#picked li")).toHaveCount(0);
    await page.locator("#question").fill("Who approves leave?");
    const second = page.waitForRequest((r) => r.url().endsWith("/api/run") && r.method() === "POST");
    await page.locator("#run").click();
    const body = (await second).postData() ?? "";
    expect(body).toContain('name="again"');
    expect(body).not.toContain("filename=");
    await expect(page.locator(".qa")).toHaveCount(2);
    await expect(page.locator(".qa").nth(0)).toContainText("Answer to: How many days of leave?");
    await expect(page.locator(".qa").nth(1)).toContainText("Answer to: Who approves leave?");
    await expect(page.locator(".qa").nth(1)).toContainText("doc.pdf, p. 2");
    await noSideScroll(page);
  });

  test("a next question without a readable answer says so", async ({ page }) => {
    await page.goto(served.url);
    await page.setInputFiles("#files", [INVOICE]);
    await page.locator("#question").fill("How many days of leave?");
    await page.locator("#run").click();
    await expect(page.locator(".qa")).toHaveCount(1);

    await page.locator("#question").fill("An unreadable one?");
    await page.locator("#run").click();
    await expect(page.locator(".qa")).toHaveCount(2);
    const latest = page.locator(".qa").nth(1);
    await expect(latest).toContainText("An unreadable one?");
    await expect(latest).toContainText("no answer the page can show");
    await expect(page.locator("#result-alert")).toContainText("no answer the page can show");
  });
});

test.describe("PoC page: access to documents and text files", () => {
  let served: Served;
  test.beforeEach(async () => {
    served = await startPackage("access", "access-docs-text.json");
  });
  test.afterEach(async () => stopPackage(served));

  test("the examples' question files are not offered as documents", async ({ page }) => {
    mkdirSync(path.join(served.dir, "sample_input"));
    copyFileSync(INVOICE, path.join(served.dir, "sample_input", "policy.pdf"));
    writeFileSync(path.join(served.dir, "sample_input", "sample_questions.txt"), "Old?\n");
    await page.goto(served.url);
    await expect(page.locator("#examples")).toContainText("policy.pdf");
    await expect(page.locator("#examples")).not.toContainText("sample_questions.txt");
  });

  test("a text file is taken with a question", async ({ page }) => {
    await page.goto(served.url);
    await page.setInputFiles("#files", [
      { name: "invoice.pdf", mimeType: "application/pdf", buffer: readFileSync(INVOICE) },
      { name: "notes.md", mimeType: "text/markdown", buffer: Buffer.from("Leave is 25 days.") },
    ]);
    await expect(page.locator("#picked li")).toHaveCount(2);
    await page.locator("#question").fill("How many days of leave?");
    await page.locator("#run").click();
    await expect(page.locator(".qa")).toHaveCount(1);
  });
});

test.describe("PoC page: access, as an agent-wired pipeline answers", () => {
  let served: Served;
  test.beforeEach(async () => {
    served = await startPackage("access-plain", "access.json");
  });
  test.afterEach(async () => stopPackage(served));

  test("an answer without its question shows the question asked and its sources", async ({ page }) => {
    await page.goto(served.url);
    await page.setInputFiles("#files", [INVOICE]);
    await page.locator("#question").fill("What does it say?");
    await page.locator("#run").click();

    const qa = page.locator(".qa");
    await expect(qa).toHaveCount(1);
    await expect(qa).toContainText("What does it say?");
    await expect(qa).toContainText("Plain answer.");
    await expect(qa).toContainText("doc.pdf, p. 3");
  });
});

test.describe("PoC page: access with no documents to add", () => {
  let served: Served;
  test.beforeEach(async () => {
    served = await startPackage("access", "access-text.json");
  });
  test.afterEach(async () => stopPackage(served));

  test("a question alone runs, and the question box is the only text field", async ({ page }) => {
    await page.goto(served.url);
    await expect(page.locator("#text-field")).toBeHidden();
    await page.locator("#question").fill("How many orders last week?");
    await page.locator("#run").click();
    await expect(page.locator(".qa")).toHaveCount(1);
    await expect(page.locator(".qa")).toContainText("Answer to: How many orders last week?");
  });
});
