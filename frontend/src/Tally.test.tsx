import { describe, expect, it } from "vitest";
import { plusAddress, refusedLabel, summarise, tallyMessage } from "./Tally";

describe("Tally helpers", () => {
  it("makes plus-addresses from an instructor code", () => {
    expect(plusAddress("me@gmail.com", "D-SS")).toBe("me+d-ss@gmail.com");
    expect(plusAddress("me@gmail.com", "Dr. Sara Saleh")).toBe("me+dr.-sara-saleh@gmail.com");
    expect(plusAddress("not-an-email", "D-SS")).toBe("");
  });
  it("summarises Tally's dry run per kind and hides empty kinds", () => {
    const rows = summarise({ refused: [], kinds: {
      timetable: { created: 2, changed: 0, ended: 1, refused: 1, unchanged: 3 },
      days_off: { created: 0, changed: 0, ended: 0, refused: 0, unchanged: 0 },
    } });
    expect(rows).toEqual([{ kind: "timetable", created: 2, changed: 0, ended: 1, refused: 1, unchanged: 3 }]);
  });
  it("explains Tally's errors in plain words, in both languages", () => {
    expect(tallyMessage("UNREACHABLE", "x", "en")).toMatch(/can't be reached/);
    expect(tallyMessage("invalid_grant", "", "ar")).toMatch(/Tally/);
    expect(tallyMessage("ERR_SOMETHING_NEW", "Tally's own words", "en")).toBe("Tally: Tally's own words");
  });
  it("names a refused row the way a person recognises it", () => {
    expect(refusedLabel("assignments", { email: "a@x.test", course_code: "CS1", tutorial_label: "G1" })).toBe("a@x.test CS1 G1");
    expect(refusedLabel("timetable", { course_code: "CS1", lecture_group: "", tutorial_labels: "G1;G2", weekday: "Sun", start_time: "08:30", room: "C-204" }))
      .toBe("CS1 G1;G2 Sun 08:30 C-204");
  });
});
