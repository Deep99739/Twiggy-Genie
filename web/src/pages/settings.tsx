import type { ReactNode } from "react";
import { PageHeading } from "../components/app-layout";
import { MemorySettings } from "../components/memory-settings";
import { ProfileForm } from "../components/profile-form";
import { SpendLimitSettings } from "../components/spend-limit-settings";
import { TokenManager } from "../components/token-manager";
import { Button } from "../components/ui/button";
import { FormError } from "../components/ui/notice";
import { useProfile } from "../lib/use-profile";

export function SettingsPage() {
  const { profile, setProfile, error, reload } = useProfile();

  return (
    <div className="max-w-[64rem]">
      <PageHeading title="Settings" />
      <SettingsSection
        id="profile"
        title="Profile"
        about="Genie and every connected assistant read this before suggesting a dish or placing an order."
      >
        {error && (
          <div className="flex flex-col items-start gap-3">
            <FormError>{error}</FormError>
            <Button variant="secondary" onClick={reload}>
              Try again
            </Button>
          </div>
        )}
        {profile ? (
          <ProfileForm profile={profile} mode="settings" onSaved={setProfile} />
        ) : (
          !error && <p className="text-sm text-muted">Loading your profile…</p>
        )}
      </SettingsSection>
      <SettingsSection
        id="memory"
        title="What Genie remembers"
        about="Genie learns your usual from orders you repeat, and offers it when you start a chat. Only you see it."
      >
        {profile ? (
          <MemorySettings profile={profile} onSaved={setProfile} />
        ) : (
          !error && <p className="text-sm text-muted">Loading…</p>
        )}
      </SettingsSection>
      <SettingsSection
        id="spend-limit"
        title="Agent spend limit"
        about="Genie and connected assistants can't set up an order above this total. Only you can change it, here; an assistant cannot."
      >
        {profile ? (
          <SpendLimitSettings profile={profile} onSaved={setProfile} />
        ) : (
          !error && <p className="text-sm text-muted">Loading…</p>
        )}
      </SettingsSection>
      <SettingsSection
        id="connect"
        title="Connect an AI assistant"
        about="A personal token lets Claude Desktop, Cursor or any MCP client order from Twiggy as you, with the same diet and allergy checks. Revoke it any time."
      >
        <TokenManager />
      </SettingsSection>
    </div>
  );
}

function SettingsSection({ id, title, about, children }: { id: string; title: string; about: string; children: ReactNode }) {
  return (
    <section
      aria-labelledby={`${id}-title`}
      id={id}
      className="grid gap-6 border-t border-line py-10 first-of-type:border-t-0 first-of-type:pt-0 xl:grid-cols-[16rem_minmax(0,1fr)] xl:gap-12"
    >
      <div>
        <h2 id={`${id}-title`} className="text-lg font-bold">
          {title}
        </h2>
        <p className="mt-2 max-w-[38ch] text-sm text-muted">{about}</p>
      </div>
      <div className="min-w-0 max-w-[40rem]">{children}</div>
    </section>
  );
}
