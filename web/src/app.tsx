import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import { AppLayout } from "./components/app-layout";
import { AuthLayout } from "./components/auth-layout";
import { LoadingScreen } from "./components/ui/loading";
import { useAuth } from "./lib/auth";
import { type Area, redirectFor } from "./lib/routing";
import { ChatPage } from "./pages/chat";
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
  const to = redirectFor(area, auth);
  if (to) {
    const from = area === "app" && to === "/login" ? location.pathname + location.search : undefined;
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
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  );
}
