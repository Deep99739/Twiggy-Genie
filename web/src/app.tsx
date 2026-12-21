import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import { AppLayout } from "./components/app-layout";
import { AuthLayout } from "./components/auth-layout";
import { LoadingScreen } from "./components/ui/loading";
import { useAuth } from "./lib/auth";
import { type Area, redirectFor, returnPath } from "./lib/routing";
import { AuthorizePage } from "./pages/authorize";
import { ChatPage } from "./pages/chat";
import { GuestGroupPage } from "./pages/group";
import { LoginPage } from "./pages/login";
import { OnboardingPage } from "./pages/onboarding";
import { OrdersPage } from "./pages/orders";
import { SafetyPage } from "./pages/safety";
import { SettingsPage } from "./pages/settings";
import { SignupPage } from "./pages/signup";

/** Renders `children` only for visitors allowed in `area`; sends the rest where they belong. */
function Guard({ area, children }: { area: Area; children: ReactNode }) {
  const auth = useAuth();
  const location = useLocation();
  if (auth.loading) return <LoadingScreen />;
  const to = redirectFor(area, auth, (location.state as { from?: unknown } | null)?.from);
  if (to) {
    const from = returnPath(area, to, location.pathname, location.search);
    return <Navigate to={to} replace state={from ? { from } : undefined} />;
  }
  return children;
}

export function App() {
  return (
    <Routes>
      <Route
        path="/login"
        element={
          <Guard area="public">
            <AuthLayout>
              <LoginPage />
            </AuthLayout>
          </Guard>
        }
      />
      <Route
        path="/signup"
        element={
          <Guard area="public">
            <AuthLayout>
              <SignupPage />
            </AuthLayout>
          </Guard>
        }
      />
      <Route
        path="/onboarding"
        element={
          <Guard area="onboarding">
            <AuthLayout wide>
              <OnboardingPage />
            </AuthLayout>
          </Guard>
        }
      />
      <Route
        path="/authorize"
        element={
          <Guard area="consent">
            <AuthLayout>
              <AuthorizePage />
            </AuthLayout>
          </Guard>
        }
      />
      <Route
        element={
          <Guard area="app">
            <AppLayout />
          </Guard>
        }
      >
        <Route path="/chat" element={<ChatPage />} />
        <Route path="/orders" element={<OrdersPage />} />
        <Route path="/safety" element={<SafetyPage />} />
        <Route path="/settings" element={<SettingsPage />} />
      </Route>
      {/* A group order's guests have no Twiggy account: no Guard, signed in or not. */}
      <Route path="/g/:code" element={<GuestGroupPage />} />
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  );
}
