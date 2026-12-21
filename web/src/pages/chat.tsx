import { MessageCircle } from "lucide-react";
import { Link } from "react-router";
import { PageHeading } from "../components/app-layout";

/** Placeholder: the Genie chat is built on this route next. */
export function ChatPage() {
  return (
    <div className="max-w-[48rem]">
      <PageHeading title="Chat with Genie" />
      <div className="flex flex-col items-start gap-4 rounded-panel border border-dashed border-line px-6 py-10">
        <MessageCircle aria-hidden="true" size={28} strokeWidth={1.6} className="text-primary" />
        <div>
          <h2 className="text-lg font-bold">Genie is almost ready</h2>
          <p className="mt-1 max-w-[46ch] text-sm text-muted">
            Chat ordering opens here soon. Meanwhile, connect Claude Desktop or Cursor and order from there.
          </p>
        </div>
        <Link
          to="/settings#connect"
          className="inline-flex min-h-11 items-center rounded-control bg-primary px-4 text-sm font-semibold text-surface hover:bg-primary-strong"
        >
          Connect an assistant
        </Link>
      </div>
    </div>
  );
}
