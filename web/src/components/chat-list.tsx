import { SquarePen, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../lib/api";
import { type ChatSummary, chatPath, groupChats } from "../lib/chats";
import { Button, IconButton } from "./ui/button";

interface ChatListProps {
  chats: readonly ChatSummary[];
  /** The one on screen; null for a new one. */
  current: string | null;
  /** Genie is answering: the chat on screen stays until it is done. */
  waiting: boolean;
  onNew: () => void;
  onDelete: (chatId: string) => Promise<void>;
}

/** Every chat, the latest first, and the way to start another. */
export function ChatList({ chats, current, waiting, onNew, onDelete }: ChatListProps) {
  return (
    <nav aria-label="Your chats" className="flex min-h-0 flex-1 flex-col gap-4">
      <Button variant="secondary" className="w-full justify-start" disabled={waiting} onClick={onNew}>
        <SquarePen aria-hidden="true" size={18} strokeWidth={1.75} />
        New chat
      </Button>
      <div className="-mx-1 min-h-0 flex-1 overflow-y-auto overscroll-contain px-1">
        {chats.length === 0 && <p className="px-3 text-[0.9375rem] text-muted">Your chats will be listed here.</p>}
        {groupChats(chats).map((group) => (
          <section key={group.label} className="mb-5">
            <h2 className="px-3 pb-1 text-sm font-semibold text-muted">{group.label}</h2>
            <ul>
              {group.chats.map((chat) => (
                <ChatRow key={chat.chat_id} chat={chat} here={chat.chat_id === current} waiting={waiting} onDelete={onDelete} />
              ))}
            </ul>
          </section>
        ))}
      </div>
    </nav>
  );
}

function ChatRow({
  chat,
  here,
  waiting,
  onDelete,
}: { chat: ChatSummary; here: boolean } & Pick<ChatListProps, "waiting" | "onDelete">) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await onDelete(chat.chat_id); // the row goes with it
    } catch (e) {
      setError(errorMessage(e, "Couldn't delete this chat."));
      setBusy(false);
    }
  }

  if (asking) {
    return (
      <li className="my-1 rounded-control bg-canvas p-3 shadow-panel">
        <p className="text-[0.9375rem] font-medium">Delete this chat? Orders stay in Orders.</p>
        {error && (
          <p role="alert" className="mt-1 text-sm text-danger">
            {error}
          </p>
        )}
        <div className="mt-2 flex gap-2">
          <Button variant="danger" autoFocus busy={busy} disabled={waiting} onClick={() => void remove()}>
            Delete
          </Button>
          <Button variant="quiet" disabled={busy} onClick={() => setAsking(false)}>
            Keep
          </Button>
        </div>
      </li>
    );
  }
  return (
    <li className={`group/chat flex items-center rounded-control transition-colors duration-150 ${here ? "bg-canvas shadow-panel" : "hover:bg-ink/5"}`}>
      <Link
        to={chatPath(chat.chat_id)}
        aria-current={here ? "page" : undefined}
        aria-disabled={waiting || undefined}
        onClick={(e) => waiting && e.preventDefault()}
        className={`block min-w-0 flex-1 truncate first-letter:uppercase rounded-control py-2.5 pl-3 text-[0.9375rem] ${here ? "font-semibold" : ""}`}
      >
        {chat.title}
      </Link>
      <IconButton
        aria-label={`Delete chat: ${chat.title}`}
        disabled={waiting}
        onClick={() => setAsking(true)}
        className={`text-muted hover:bg-transparent hover:text-danger ${here ? "" : "[@media(hover:hover)]:not-group-hover/chat:not-focus-visible:opacity-0!"}`}
      >
        <Trash2 aria-hidden="true" size={16} strokeWidth={1.75} />
      </IconButton>
    </li>
  );
}

/** The same list in a drawer, where there is no room for it beside the conversation. */
export function ChatDrawer({ onClose, ...list }: ChatListProps & { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal();
    return () => el?.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-label="Your chats"
      onClose={onClose}
      onClick={(e) => {
        // On the backdrop, or on a chat: either way it has done its job.
        if (e.target === dialog.current || (e.target as Element).closest("a:not([aria-disabled])")) onClose();
      }}
      className="chat-drawer m-0 h-dvh max-h-none w-[min(20rem,88vw)] max-w-none bg-page text-ink backdrop:bg-ink/50"
    >
      <div className="flex h-full flex-col gap-3 p-4">
        <div className="flex items-center justify-between pl-1">
          <p className="title-section">Chats</p>
          <IconButton aria-label="Close" onClick={onClose}>
            <X aria-hidden="true" size={20} strokeWidth={1.75} />
          </IconButton>
        </div>
        <ChatList {...list} />
      </div>
    </dialog>
  );
}
