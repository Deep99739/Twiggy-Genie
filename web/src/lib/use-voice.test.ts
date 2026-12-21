import { describe, expect, it } from "vitest";
import { speechApis, transcriptOf, voiceError } from "./use-voice";

class FakeRecognition {}
class FakeUtterance {}
const synthesis = { speak() {}, cancel() {}, speaking: false };

describe("speechApis", () => {
  it("is null when window.SpeechRecognition and webkitSpeechRecognition are both missing", () => {
    expect(speechApis({ speechSynthesis: synthesis, SpeechSynthesisUtterance: FakeUtterance })).toBeNull();
  });

  it("is null without speech output", () => {
    expect(speechApis({ SpeechRecognition: FakeRecognition })).toBeNull();
    expect(speechApis({ SpeechRecognition: FakeRecognition, speechSynthesis: synthesis })).toBeNull();
  });

  it("is null outside a browser", () => {
    expect(speechApis(undefined)).toBeNull();
  });

  it("takes the standard recognition, or Chrome's prefixed one", () => {
    const standard = speechApis({
      SpeechRecognition: FakeRecognition,
      speechSynthesis: synthesis,
      SpeechSynthesisUtterance: FakeUtterance,
    });
    expect(standard?.Recognition).toBe(FakeRecognition);
    expect(standard?.synthesis).toBe(synthesis);
    const prefixed = speechApis({
      webkitSpeechRecognition: FakeRecognition,
      speechSynthesis: synthesis,
      SpeechSynthesisUtterance: FakeUtterance,
    });
    expect(prefixed?.Recognition).toBe(FakeRecognition);
  });
});

describe("transcriptOf", () => {
  const result = (text: string, isFinal = true) => Object.assign([{ transcript: text }], { isFinal });

  it("joins the final results from resultIndex on, trimmed", () => {
    expect(transcriptOf({ resultIndex: 0, results: [result(" one mysore "), result("masala dosa ")] })).toBe(
      "one mysore masala dosa",
    );
    expect(transcriptOf({ resultIndex: 1, results: [result("old"), result("yes")] })).toBe("yes");
  });

  it("ignores interim results and anything malformed", () => {
    expect(transcriptOf({ resultIndex: 0, results: [result("maybe", false)] })).toBe("");
    expect(transcriptOf({})).toBe("");
    expect(transcriptOf(null)).toBe("");
    expect(transcriptOf({ resultIndex: 0, results: [[{ transcript: 5 }]] })).toBe("");
  });
});

describe("voiceError", () => {
  it("explains a blocked microphone, and stays quiet when nothing was said", () => {
    expect(voiceError("not-allowed")).toBe("Microphone access is blocked. Allow it in your browser to talk to Genie.");
    expect(voiceError("service-not-allowed")).toBe(
      "Microphone access is blocked. Allow it in your browser to talk to Genie.",
    );
    expect(voiceError("no-speech")).toBeNull();
    expect(voiceError("aborted")).toBeNull();
    expect(voiceError("network")).toBe("Couldn't hear that. Try again, or type your message.");
  });
});
