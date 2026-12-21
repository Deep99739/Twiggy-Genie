import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "./api";
import type { Profile, ProfileEnvelope } from "./types";

/** The signed-in user's profile from GET /api/v1/profile. */
export function useProfile() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setProfile((await api<ProfileEnvelope>("/api/v1/profile")).profile);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't load your profile.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return { profile, setProfile, error, reload: load };
}
