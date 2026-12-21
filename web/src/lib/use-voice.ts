// Talking to Genie: push-to-talk with the browser's speech recognition (en-IN), and
// replies read aloud with its speech synthesis. Both are needed; without either, voice is
// unsupported and the mic is not shown. The browser's own types are not relied on, since
// Chrome's recognition is still prefixed.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export const VOICE_LANG = "en-IN";
/** How long the words heard stay in the box before they are sent. */
export const HEARD_SHOWN_MS = 1000;

interface RecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: unknown) => void) | null;
  onend: (() => void) | null;
  onerror: ((event: { error?: unknown }) => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

interface UtteranceLike {
  lang: string;
}

interface SynthesisLike {
  speak(utterance: UtteranceLike): void;
  cancel(): void;
}

export interface SpeechApis {
  Recognition: new () => RecognitionLike;
  Utterance: new (text: string) => UtteranceLike;
  synthesis: SynthesisLike;
}

function isConstructor(value: unknown): value is new (...args: never[]) => unknown {
  return typeof value === "function";
}

/** The browser's speech APIs, or null when either recognition or synthesis is missing. */
export function speechApis(win: unknown): SpeechApis | null {
  if (typeof win !== "object" || win === null) return null;
  const w = win as Record<string, unknown>;
  const Recognition = w.SpeechRecognition ?? w.webkitSpeechRecognition;
  const Utterance = w.SpeechSynthesisUtterance;
  const synthesis = w.speechSynthesis as Partial<SynthesisLike> | undefined;
  if (!isConstructor(Recognition) || !isConstructor(Utterance)) return null;
  if (typeof synthesis?.speak !== "function" || typeof synthesis.cancel !== "function") return null;
  return {
    Recognition: Recognition as SpeechApis["Recognition"],
    Utterance: Utterance as SpeechApis["Utterance"],
    synthesis: synthesis as SynthesisLike,
  };
}

/** The final words in a recognition result event, trimmed; "" when there are none. */
export function transcriptOf(event: unknown): string {
  if (typeof event !== "object" || event === null) return "";
  const { resultIndex, results } = event as { resultIndex?: unknown; results?: unknown };
  if (typeof resultIndex !== "number" || typeof results !== "object" || results === null) return "";
  const list = results as ArrayLike<unknown>;
  const words: string[] = [];
  for (let i = resultIndex; i < list.length; i++) {
    const result = list[i] as (ArrayLike<{ transcript?: unknown }> & { isFinal?: unknown }) | undefined;
    if (!result || result.isFinal !== true) continue;
    const text = result[0]?.transcript;
    if (typeof text === "string" && text.trim()) words.push(text.trim());
  }
  return words.join(" ");
}

const BLOCKED = "Microphone access is blocked. Allow it in your browser to talk to Genie.";
const NOT_HEARD = "Couldn't hear that. Try again, or type your message.";

/** What to tell the user about a recognition error; null when there is nothing to say
 * (silence, or the user stopped it). */
export function voiceError(code: unknown): string | null {
  if (code === "not-allowed" || code === "service-not-allowed") return BLOCKED;
  if (code === "no-speech" || code === "aborted") return null;
  return NOT_HEARD;
}

export interface Voice {
  supported: boolean;
  listening: boolean;
  /** A recognition error to show, if any. */
  error: string | null;
  start(): void;
  stop(): void;
  speak(text: string): void;
  cancelSpeech(): void;
}

/** Push-to-talk and read-aloud. `onHeard` gets the words of each finished utterance. */
export function useVoice(onHeard: (text: string) => void): Voice {
  const apis = useMemo(() => speechApis(typeof window === "undefined" ? undefined : window), []);
  const [listening, setListening] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const recognition = useRef<RecognitionLike | null>(null);
  const heard = useRef(onHeard);

  useEffect(() => {
    heard.current = onHeard;
  }, [onHeard]);

  const cancelSpeech = useCallback(() => {
    apis?.synthesis.cancel();
  }, [apis]);

  const start = useCallback(() => {
    if (!apis || recognition.current) return;
    cancelSpeech(); // the user is talking now
    setError(null);
    const r = new apis.Recognition();
    r.lang = VOICE_LANG;
    r.continuous = false;
    r.interimResults = false;
    r.maxAlternatives = 1;
    r.onresult = (event) => {
      const text = transcriptOf(event);
      if (text) heard.current(text);
    };
    r.onerror = (event) => setError(voiceError(event?.error));
    r.onend = () => {
      recognition.current = null;
      setListening(false);
    };
    recognition.current = r;
    setListening(true);
    try {
      r.start();
    } catch {
      recognition.current = null;
      setListening(false);
      setError(NOT_HEARD);
    }
  }, [apis, cancelSpeech]);

  const stop = useCallback(() => {
    recognition.current?.stop();
  }, []);

  const speak = useCallback(
    (text: string) => {
      if (!apis || !text.trim()) return;
      apis.synthesis.cancel();
      const utterance = new apis.Utterance(text);
      utterance.lang = VOICE_LANG;
      apis.synthesis.speak(utterance);
    },
    [apis],
  );

  useEffect(
    () => () => {
      recognition.current?.abort();
      apis?.synthesis.cancel();
    },
    [apis],
  );

  return { supported: apis !== null, listening, error, start, stop, speak, cancelSpeech };
}
