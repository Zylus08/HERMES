import assert from "node:assert/strict";
import test from "node:test";
import { clock, pretty, safeLink } from "../src/presentation.ts";

test("manual handoff accepts an explicit credentialless HTTPS destination", () => {
  assert.equal(safeLink("https://careers.example/role"), "https://careers.example/role");
  for (const value of [null, "", "javascript:alert(1)", "file:///C:/example", "//careers.example", "https://name:token@careers.example"]) {
    assert.equal(safeLink(value), undefined);
  }
});

test("a calendar date preserves the announced calendar day", () => {
  assert.match(clock("2028-05-02"), /May.*2|2.*May/);
  assert.equal(clock(null), "Pending");
  assert.equal(clock("not a date"), "not a date");
});

test("status formatting preserves the verified and unverified distinction", () => {
  assert.equal(pretty("SUBMISSION_VERIFIED"), "Submission verified");
  assert.equal(pretty("SUBMITTED_UNVERIFIED"), "Submitted unverified");
  assert.equal(pretty(undefined), "Unknown");
});
