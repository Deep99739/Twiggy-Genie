import { PageHeading } from "../components/app-layout";
import { CopyField } from "../components/copy-field";
import { CreateToken, TokenList } from "../components/token-manager";
import { mcpUrl, useTokens } from "../lib/tokens";

/** Order from another assistant: the address to give it, or a token for apps without sign-in. */
export function ConnectPage() {
  const tokens = useTokens();
  return (
    <div className="wrap max-w-[47.5rem] pt-8 pb-24 nav:pt-14">
      <PageHeading title="Connect your assistant" lede="Then ask it for food, the same way you ask Genie." />
      <CopyField label="Twiggy's address" value={mcpUrl()} copyLabel="Copy address" />

      <section aria-labelledby="with-claude" className="mt-12">
        <h2 id="with-claude" className="title-section">
          In Claude
        </h2>
        <ol className="mt-4 list-decimal space-y-2 pl-5 marker:text-muted">
          <li>In Claude's settings, find Connectors and add a custom connector.</li>
          <li>Paste Twiggy's address and connect.</li>
          <li>Claude sends you back to Twiggy to approve it.</li>
        </ol>
      </section>

      <section aria-labelledby="with-token" className="mt-12">
        <h2 id="with-token" className="title-section">
          In Cursor and other apps
        </h2>
        <p className="mt-1 mb-5 text-muted">
          These use a token instead of signing in. Create one, then paste the settings Twiggy shows with it.
        </p>
        <CreateToken tokens={tokens} />
      </section>

      <section aria-labelledby="your-tokens" className="mt-12">
        <h2 id="your-tokens" className="title-section mb-4">
          Your tokens
        </h2>
        <TokenList tokens={tokens} />
      </section>
    </div>
  );
}
