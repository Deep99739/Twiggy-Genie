import { useCallback, useEffect } from "react";
import { useLocation } from "react-router";
import { PageHeading, useFrame } from "../components/app-layout";
import { ApproveSettings } from "../components/approve-settings";
import { MemorySettings } from "../components/memory-settings";
import { ProfileForm } from "../components/profile-form";
import { SettingsCard, SettingsFrame } from "../components/settings-frame";
import { SpendLimitSettings } from "../components/spend-limit-settings";
import { Button, ButtonLink } from "../components/ui/button";
import { FormError, LoadError } from "../components/ui/notice";
import type { Profile } from "../lib/types";
import { useLogOut } from "../lib/use-log-out";
import { useProfile } from "../lib/use-profile";

export function SettingsPage() {
  const { profile, setProfile, error, reload } = useProfile();
  const { profileSaved } = useFrame();
  const leaving = useLogOut();
  const { hash, key } = useLocation();
  const loaded = profile !== null;

  // The parts are there only once the profile is, so the address's #part is gone to then.
  useEffect(() => {
    if (loaded && hash) document.getElementById(hash.slice(1))?.scrollIntoView();
  }, [loaded, hash, key]);

  const onSaved = useCallback(
    (saved: Profile) => {
      setProfile(saved);
      profileSaved(saved);
    },
    [setProfile, profileSaved],
  );

  return (
    <SettingsFrame>
      <PageHeading title="Settings" />
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {!profile && !error && <LoadingCard />}
      <div className="grid gap-5">
        {profile && (
          <>
            <SettingsCard id="profile" title="What you eat" about="Applies here and in every assistant you connect.">
              <ProfileForm profile={profile} mode="settings" onSaved={onSaved} />
            </SettingsCard>
            <SettingsCard
              id="spend-limit"
              title="Agent spend limit"
              about="Genie and connected assistants can't set up an order above this total. Only you can change it, here."
            >
              <SpendLimitSettings profile={profile} onSaved={onSaved} />
            </SettingsCard>
            <SettingsCard
              id="approve"
              title="Approve orders on Twiggy"
              about="For Claude and other connected assistants. Genie and this website always ask you themselves."
            >
              <ApproveSettings profile={profile} onSaved={onSaved} />
            </SettingsCard>
            <SettingsCard
              id="memory"
              title="What Genie remembers"
              about="Genie learns your usual from orders you repeat, and offers it when you start a chat. You and the assistants you connect can see it."
            >
              <MemorySettings profile={profile} onSaved={onSaved} />
            </SettingsCard>
          </>
        )}
        <SettingsCard
          id="connect"
          title="Connected assistants"
          about="Order from Claude, Cursor and other apps as you."
          action={
            <ButtonLink to="/connect" variant="secondary">
              Manage connections
            </ButtonLink>
          }
        />
        <SettingsCard
          id="safety"
          title="What was stopped"
          about="Dishes and orders Twiggy refused for you, and restaurant text it removed."
          action={
            <ButtonLink to="/safety" variant="secondary">
              See what was stopped
            </ButtonLink>
          }
        />
        <SettingsCard
          id="log-out"
          title="Log out"
          about="Connected assistants stay connected."
          action={
            <Button variant="secondary" busy={leaving.busy} onClick={() => void leaving.logOut()}>
              Log out
            </Button>
          }
        />
        <FormError>{leaving.error}</FormError>
      </div>
    </SettingsFrame>
  );
}

function LoadingCard() {
  return (
    <div aria-busy="true" className="card mb-5 grid gap-4">
      <p className="sr-only">Loading your profile…</p>
      <div aria-hidden="true" className="skeleton h-6 w-40" />
      <div aria-hidden="true" className="grid gap-3 sm:grid-cols-2">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="skeleton h-18 rounded-2xl" />
        ))}
      </div>
    </div>
  );
}
