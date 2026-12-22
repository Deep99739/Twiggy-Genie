import { useCallback, useState } from "react";
import { errorMessage } from "./api";
import { useAuth } from "./auth";

/** Logging out from a button: busy while it is sent, and why when it did not work. */
export function useLogOut() {
  const { logout } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const logOut = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      await logout(); // the page's guard then shows the login page
    } catch (e) {
      setError(errorMessage(e, "Couldn't log you out. Try again."));
      setBusy(false);
    }
  }, [logout]);

  return { busy, error, logOut };
}
