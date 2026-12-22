import { PageHeading } from "../components/app-layout";
import { CopyField } from "../components/copy-field";
import { SettingsCard, SettingsFrame } from "../components/settings-frame";
import { CreateToken, TokenList } from "../components/token-manager";
import { mcpUrl, useTokens } from "../lib/tokens";

/** Order from another assistant: the address to give it, or a token for apps without sign-in. */
export function ConnectPage() {
  const tokens = useTokens();
  return (
    <SettingsFrame>
      <PageHeading title="Connect your assistant" lede="Then ask it for food, the same way you ask Genie." />
      <div className="grid gap-5">
        <SettingsCard id="with-claude" title="In Claude" about="Claude signs in to Twiggy, and you approve it here.">
          <CopyField label="Twiggy's address" value={mcpUrl()} copyLabel="Copy address" />
          <ol className="mt-6 grid gap-4">
            {[
              "In Claude's settings, find Connectors and add a custom connector.",
              "Paste Twiggy's address and connect.",
              "Claude sends you back to Twiggy to approve it.",
            ].map((step, i) => (
              <li key={step} className="grid grid-cols-[1.75rem_minmax(0,1fr)] items-start gap-3">
                <span aria-hidden="true" className="tabular grid size-7 place-items-center rounded-full bg-cream text-sm font-semibold">
                  {i + 1}
                </span>
                <span className="pt-0.5">{step}</span>
              </li>
            ))}
          </ol>
        </SettingsCard>
        <SettingsCard
          id="with-token"
          title="In Cursor and other apps"
          about="These use a token instead of signing in. Create one, then paste the settings Twiggy shows with it."
        >
          <CreateToken tokens={tokens} />
        </SettingsCard>
        <SettingsCard id="your-tokens" title="Your tokens">
          <TokenList tokens={tokens} />
        </SettingsCard>
      </div>
    </SettingsFrame>
  );
}
