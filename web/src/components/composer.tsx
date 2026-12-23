import { ArrowUp, ShieldCheck, Square } from "lucide-react";
import type { FormEvent, Ref } from "react";
import { Link } from "react-router";
import { rulesText } from "../lib/profile";
import type { Profile } from "../lib/types";
import { MAX_MESSAGE_CHARS } from "../lib/use-genie-chat";
import type { VoiceComposer } from "../lib/use-voice-composer";
import { MicButton } from "./chat/mic-button";

interface ComposerProps {
  composer: VoiceComposer;
  /** The conversation is still loading. */
  loading: boolean;
  /** Genie is answering. The next message can be written meanwhile, and sent after. */
  streaming: boolean;
  stopping: boolean;
  onStop: () => void;
  inputRef: Ref<HTMLTextAreaElement>;
  /** Whose rules every dish is checked against; null until it has loaded. */
  profile: Profile | null;
}

const ROUND =
  "inline-flex size-11 shrink-0 items-center justify-center rounded-full transition-[transform,background-color] duration-150 ease-out-strong active:scale-[.97]";

/** The message box: type or talk, then send. It grows with what is typed, and says which
 * rules Genie is keeping to. */
export function Composer({ composer, loading, streaming, stopping, onStop, inputRef, profile }: ComposerProps) {
  function onSubmit(e: FormEvent) {
    e.preventDefault();
    composer.submitDraft();
  }
  return (
    <form
      onSubmit={onSubmit}
      className="rounded-[1.5rem] border border-field bg-canvas shadow-lift transition-[border-color,box-shadow] duration-150 focus-within:border-ink focus-within:ring-4 focus-within:ring-gold/30"
    >
      <label htmlFor="genie-message" className="sr-only">
        Message Genie
      </label>
      <textarea
        id="genie-message"
        ref={inputRef}
        rows={1}
        value={composer.draft}
        maxLength={MAX_MESSAGE_CHARS}
        disabled={loading}
        onChange={(e) => composer.setDraft(e.target.value)}
        onKeyDown={composer.onKeyDown}
        placeholder={streaming ? "Genie is answering…" : "Ask for a dish, a mood or a budget"}
        className="field-sizing-content block max-h-40 min-h-13 w-full resize-none bg-transparent px-5 pt-4 pb-1 text-[1.0625rem] outline-none placeholder:text-muted"
      />
      <div className="flex items-center gap-1 p-2 pl-3">
        {profile && (
          <Link
            to="/settings"
            className="flex min-h-11 min-w-0 items-center gap-2 rounded-full px-2.5 text-[0.9375rem] text-muted transition-colors duration-150 hover:bg-soft hover:text-ink"
          >
            <ShieldCheck aria-hidden="true" size={18} strokeWidth={1.75} className="shrink-0 text-ok" />
            <span className="sr-only">Your rules: </span>
            <span className="truncate">{rulesText(profile)}</span>
          </Link>
        )}
        {composer.mic && (
          <p role="status" className="ml-auto min-w-0 truncate pl-2 text-[0.9375rem] text-muted">
            {composer.status}
          </p>
        )}
        <div className={`flex shrink-0 gap-1 ${composer.mic ? "" : "ml-auto"}`}>
          {composer.mic && <MicButton {...composer.mic} />}
          {streaming ? (
            <button
              type="button"
              aria-label="Stop the reply"
              title="Stop the reply"
              disabled={stopping}
              onClick={onStop}
              className={`${ROUND} bg-ink text-canvas hover:bg-ink-hover disabled:opacity-60`}
            >
              <Square aria-hidden="true" size={14} fill="currentColor" strokeWidth={0} />
            </button>
          ) : (
            <button
              type="submit"
              aria-label="Send"
              disabled={loading || !composer.draft.trim()}
              className={`${ROUND} bg-tomato text-canvas hover:bg-tomato-deep disabled:bg-cream disabled:text-muted`}
            >
              <ArrowUp aria-hidden="true" size={20} strokeWidth={2.25} />
            </button>
          )}
        </div>
      </div>
    </form>
  );
}
