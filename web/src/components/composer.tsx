import { ArrowUp } from "lucide-react";
import type { FormEvent, Ref } from "react";
import { MAX_MESSAGE_CHARS } from "../lib/use-genie-chat";
import type { VoiceComposer } from "../lib/use-voice-composer";
import { MicButton } from "./chat/mic-button";

interface ComposerProps {
  composer: VoiceComposer;
  /** Genie is answering, or the conversation is still loading. */
  blocked: boolean;
  streaming: boolean;
  inputRef: Ref<HTMLTextAreaElement>;
}

/** The message box: type or talk, then send. It grows with what is typed. */
export function Composer({ composer, blocked, streaming, inputRef }: ComposerProps) {
  function onSubmit(e: FormEvent) {
    e.preventDefault();
    composer.submitDraft();
  }
  return (
    <form onSubmit={onSubmit}>
      <label htmlFor="genie-message" className="sr-only">
        Message Genie
      </label>
      <div className="flex items-end gap-1 rounded-[1.75rem] border border-field bg-canvas p-1.5 pl-5 transition-colors duration-150 focus-within:border-ink hover:border-muted focus-within:hover:border-ink">
        <textarea
          id="genie-message"
          ref={inputRef}
          rows={1}
          value={composer.draft}
          maxLength={MAX_MESSAGE_CHARS}
          disabled={blocked}
          onChange={(e) => composer.setDraft(e.target.value)}
          onKeyDown={composer.onKeyDown}
          placeholder="Ask for food"
          className="field-sizing-content max-h-40 min-h-11 min-w-0 flex-1 resize-none bg-transparent py-2.5 outline-none placeholder:text-muted"
        />
        {composer.mic && <MicButton {...composer.mic} />}
        <button
          type="submit"
          aria-label="Send"
          aria-busy={streaming || undefined}
          disabled={blocked || !composer.draft.trim()}
          className="inline-flex size-11 shrink-0 items-center justify-center rounded-full bg-tomato text-canvas transition-[transform,background-color] duration-150 ease-out-strong hover:bg-tomato-deep active:scale-[.97] disabled:bg-cream disabled:text-muted"
        >
          {streaming ? (
            <span aria-hidden="true" className="size-4 animate-spin rounded-full border-2 border-current border-r-transparent" />
          ) : (
            <ArrowUp aria-hidden="true" size={20} strokeWidth={2.25} />
          )}
        </button>
      </div>
      {composer.mic && (
        <p role="status" className="min-h-6 px-5 text-muted nav:-mb-4">
          {composer.status}
        </p>
      )}
    </form>
  );
}
