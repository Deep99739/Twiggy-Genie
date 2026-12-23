// The chat composer's behaviour: the draft, sending it, and talking to Genie. Words heard
// are shown in the box for HEARD_SHOWN_MS, then sent as a spoken message, unless the user
// types or clicks the mic again first. A spoken message's reply is read aloud; typing,
// talking, sending or clicking in the conversation stops that. The page only renders.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { HEARD_SHOWN_MS, useVoice } from "./use-voice";

export interface HeardQueue {
  /** Show these words, and send them after the delay. Replaces anything pending. */
  hear(text: string): void;
  cancel(): void;
  pending(): boolean;
}

export function createHeardQueue(delayMs: number, onSend: (text: string) => void): HeardQueue {
  let timer: ReturnType<typeof setTimeout> | null = null;
  const cancel = () => {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  };
  return {
    hear(text) {
      cancel();
      timer = setTimeout(() => {
        timer = null;
        onSend(text);
      }, delayMs);
    },
    cancel,
    pending: () => timer !== null,
  };
}

/** Enter sends; Shift+Enter is a new line; nothing is sent mid-composition (IME). */
export function isSendKey(e: { key: string; shiftKey: boolean; isComposing: boolean }): boolean {
  return e.key === "Enter" && !e.shiftKey && !e.isComposing;
}

type Send = (text: string, options?: { voice?: boolean; onRefused?: () => void }) => Promise<string | null>;

export interface MicProps {
  listening: boolean;
  disabled: boolean;
  onStart: () => void;
  onStop: () => void;
}

export interface VoiceComposer {
  draft: string;
  /** For the text box's onChange: typing stops speech and any pending spoken send. */
  setDraft(text: string): void;
  /** Send `text` (a chip, a card's button, the box). If it can't go now, or is refused,
   * it stays in the box. */
  submit(text: string): void;
  submitDraft(): void;
  onKeyDown(e: { key: string; shiftKey: boolean; nativeEvent: { isComposing: boolean }; preventDefault(): void }): void;
  /** Stop Genie talking (a click in the conversation: a chip, Confirm). */
  interrupt(): void;
  /** Props for the mic button; null when the browser can't listen and speak. */
  mic: MicProps | null;
  /** "Listening…", a recognition error, or null. */
  status: string | null;
}

export function useVoiceComposer(send: Send, blocked: boolean): VoiceComposer {
  const [draft, setDraftState] = useState("");
  const blockedNow = useRef(blocked);
  const speakNow = useRef<(text: string) => void>(() => undefined);

  useEffect(() => {
    blockedNow.current = blocked;
  }, [blocked]);

  /** Read at the moment of sending, never from an older render. */
  const deliver = useCallback(
    (text: string, spoken: boolean) => {
      if (!text.trim()) return;
      if (blockedNow.current) {
        setDraftState(text); // can't go now: keep it in the box rather than lose it
        return;
      }
      setDraftState("");
      void send(text, { voice: spoken, onRefused: () => setDraftState(text) }).then((said) => {
        if (said) speakNow.current(said);
      });
    },
    [send],
  );

  const queue = useMemo(() => createHeardQueue(HEARD_SHOWN_MS, (text) => deliver(text, true)), [deliver]);
  useEffect(() => () => queue.cancel(), [queue]);

  const onHeard = useCallback(
    (text: string) => {
      setDraftState(text);
      queue.hear(text);
    },
    [queue],
  );
  const voice = useVoice(onHeard);
  useEffect(() => {
    speakNow.current = voice.speak;
  }, [voice.speak]);

  const { cancelSpeech, start, stop } = voice;

  const setDraft = useCallback(
    (text: string) => {
      cancelSpeech();
      queue.cancel();
      setDraftState(text);
    },
    [cancelSpeech, queue],
  );

  const submit = useCallback(
    (text: string) => {
      cancelSpeech();
      queue.cancel();
      deliver(text, false);
    },
    [cancelSpeech, queue, deliver],
  );

  const submitDraft = useCallback(() => submit(draft), [submit, draft]);

  const onKeyDown: VoiceComposer["onKeyDown"] = (e) => {
    if (isSendKey({ key: e.key, shiftKey: e.shiftKey, isComposing: e.nativeEvent.isComposing })) {
      e.preventDefault();
      submitDraft();
    }
  };

  const onStart = useCallback(() => {
    queue.cancel(); // a new utterance replaces the words waiting to be sent
    start(); // and starting to talk stops the speech
  }, [queue, start]);

  const mic: MicProps | null = voice.supported
    ? { listening: voice.listening, disabled: blocked, onStart, onStop: stop }
    : null;

  return {
    draft,
    setDraft,
    submit,
    submitDraft,
    onKeyDown,
    interrupt: cancelSpeech,
    mic,
    status: voice.listening ? "Listening…" : voice.error,
  };
}
