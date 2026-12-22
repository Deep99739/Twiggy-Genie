import type { ReactNode } from "react";
import { Link } from "react-router";
import { PageHeading } from "../components/app-layout";
import { MemorySettings } from "../components/memory-settings";
import { ProfileForm } from "../components/profile-form";
import { SpendLimitSettings } from "../components/spend-limit-settings";
import { Button, ButtonLink } from "../components/ui/button";
import { LoadError } from "../components/ui/notice";
import { useAuth } from "../lib/auth";
import { useProfile } from "../lib/use-profile";

export function SettingsPage() {
  const { logout } = useAuth();
  const { profile, setProfile, error, reload } = useProfile();

  return (
    <div className="wrap max-w-[64rem] pt-8 pb-24 nav:pt-14">
      <PageHeading title="Settings" />
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {!profile && !error && <p className="mb-10 text-muted">Loading your profile…</p>}
      {profile && (
        <>
          <Section id="profile" title="What you eat" about="Applies here and in every assistant you connect.">
            <ProfileForm profile={profile} mode="settings" onSaved={setProfile} />
          </Section>
          <Section
            id="spend-limit"
            title="Agent spend limit"
            about="Genie and connected assistants can't set up an order above this total. Only you can change it, here."
          >
            <SpendLimitSettings profile={profile} onSaved={setProfile} />
          </Section>
          <Section
            id="memory"
            title="What Genie remembers"
            about="Genie learns your usual from orders you repeat, and offers it when you start a chat. Only you see it."
          >
            <MemorySettings profile={profile} onSaved={setProfile} />
          </Section>
        </>
      )}
      <Section id="connect" title="Connected assistants" about="Order from Claude, Cursor and other apps as you.">
        <ButtonLink variant="secondary" to="/connect">
          Manage connections
        </ButtonLink>
      </Section>
      <Section
        id="safety"
        title="What was stopped"
        about="Dishes and orders Twiggy refused for you, and restaurant text it removed."
      >
        <Link to="/safety" className="link inline-flex min-h-11 items-center">
          See what was stopped
        </Link>
      </Section>
      <Section id="log-out" title="Log out" about="Connected assistants stay connected.">
        <Button variant="secondary" onClick={() => void logout()}>
          Log out
        </Button>
      </Section>
    </div>
  );
}

function Section({ id, title, about, children }: { id: string; title: string; about: string; children: ReactNode }) {
  return (
    <section
      aria-labelledby={`${id}-title`}
      id={id}
      className="grid gap-6 border-t border-line py-10 nav:grid-cols-[17.5rem_minmax(0,1fr)] nav:gap-16"
    >
      <div>
        <h2 id={`${id}-title`} className="title-section">
          {title}
        </h2>
        <p className="mt-2 text-muted">{about}</p>
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  );
}
