// @vitest-environment jsdom
import { test, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { StudentJai } from "./StudentJai";
afterEach(() => { cleanup(); vi.unstubAllGlobals(); try { sessionStorage.clear(); } catch { /* none */ } });

test("student JAI asks the read-only endpoint and sends the conversation context back", async () => {
  const bodies: Record<string, unknown>[] = [];
  const replies = [
    { text: ["Your Maths sessions:", "Sunday · 09:00–10:30 · Maths (lecture, M1) · room A1"], choices: [{ label: "Other sections", text: "all other Maths sessions" }], context: { day: null, course: "Maths" } },
    { text: ["Maths:", "lecture: Dr. Test"], choices: [], context: { day: null, course: "Maths" } },
  ];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    expect(path).toBe("/api/me/assistant");
    expect(options?.method).toBe("POST");
    bodies.push(JSON.parse(String(options?.body)));
    return { ok: true, status: 200, json: async () => replies.shift() };
  }));
  render(<StudentJai lang="en" />);
  fireEvent.click(screen.getByRole("button", { name: /Ask JAI/ }));
  fireEvent.change(screen.getByLabelText("Message to JAI"), { target: { value: "where is maths" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(/room A1/);
  expect(screen.getByRole("button", { name: "Other sections" })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Message to JAI"), { target: { value: "who teaches it" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("lecture: Dr. Test");
  await waitFor(() => expect(bodies).toEqual([{ text: "where is maths" }, { text: "who teaches it", course: "Maths" }]));
});
