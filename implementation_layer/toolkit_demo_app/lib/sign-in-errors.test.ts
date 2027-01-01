import { expect, spyOn, test } from "bun:test";
import { logSignInProblem, signInProblemMessage } from "./sign-in-errors";

test("the page and the log take only known problems", () => {
  expect(signInProblemMessage("rejected")).toContain("not approved");
  expect(signInProblemMessage("unconfirmed")).toContain("Confirm your e-mail");
  expect(signInProblemMessage("<b>")).toBeNull();
  const log = spyOn(console, "warn").mockImplementation(() => {});
  logSignInProblem("bad\nline");
  expect(log).toHaveBeenCalledWith(
    "[auth] GAIK account sign-in failed: unknown",
  );
  log.mockRestore();
});
