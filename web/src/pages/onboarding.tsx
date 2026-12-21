import { useNavigate } from "react-router";
import { AuthHeading } from "../components/auth-layout";
import { ProfileForm } from "../components/profile-form";
import { Button } from "../components/ui/button";
import { FormError } from "../components/ui/notice";
import { useAuth } from "../lib/auth";
import { useProfile } from "../lib/use-profile";

export function OnboardingPage() {
  const { user, refresh } = useAuth();
  const navigate = useNavigate();
  const { profile, error, reload } = useProfile();
  const firstName = user?.name.split(/\s+/)[0];

  return (
    <>
      <AuthHeading
        title={firstName ? `How do you eat, ${firstName}?` : "How do you eat?"}
        lede="Genie only shows dishes that fit. You can change any of this later in Settings."
      />
      {error && (
        <div className="flex flex-col items-start gap-3">
          <FormError>{error}</FormError>
          <Button variant="secondary" onClick={reload}>
            Try again
          </Button>
        </div>
      )}
      {profile && (
        <ProfileForm
          profile={profile}
          mode="onboarding"
          onSaved={async () => {
            await refresh();
            navigate("/chat", { replace: true });
          }}
        />
      )}
    </>
  );
}
