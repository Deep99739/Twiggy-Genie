import { type ReactNode, useEffect } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import { AppLayout } from "./components/app-layout";
import { BareLayout, PlateLayout } from "./components/bare-layout";
import { LoadingScreen } from "./components/ui/loading";
import { useAuth } from "./lib/auth";
import { type Area, redirectFor, returnPath } from "./lib/routing";
import { ApprovePage } from "./pages/approve";
import { AuthorizePage } from "./pages/authorize";
import { ChatPage } from "./pages/chat";
import { ConnectPage } from "./pages/connect";
import { GuestGroupPage } from "./pages/group";
import { HomePage } from "./pages/home";
import { LoginPage } from "./pages/login";
import { NotFoundPage } from "./pages/not-found";
import { OnboardingPage } from "./pages/onboarding";
import { OrderPage } from "./pages/order";
import { OrdersPage } from "./pages/orders";
import { PhotosPage } from "./pages/photos";
import { RestaurantPage } from "./pages/restaurant";
import { RestaurantsPage } from "./pages/restaurants";
import { SafetyPage } from "./pages/safety";
import { SettingsPage } from "./pages/settings";
import { SignupPage } from "./pages/signup";

/** Renders `children` only for visitors allowed in `area`; sends the rest where they belong. */
function Guard({ area, children }: { area: Area; children: ReactNode }) {
  const auth = useAuth();
  const location = useLocation();
  const { loggedOut, settleLogout } = auth;
  useEffect(() => {
    if (area === "public" && loggedOut) settleLogout();
  }, [area, loggedOut, settleLogout]);
  if (auth.loading) return <LoadingScreen />;
  const to = redirectFor(area, auth, (location.state as { from?: unknown } | null)?.from);
  if (to) {
    const from = auth.loggedOut ? undefined : returnPath(area, to, location.pathname, location.search);
    return <Navigate to={to} replace state={from ? { from } : undefined} />;
  }
  return children;
}

export function App() {
  return (
    <Routes>
      {/* The home page is for everyone, signed in or not: no Guard. */}
      <Route path="/" element={<HomePage />} />
      <Route
        path="/login"
        element={
          <Guard area="public">
            <PlateLayout dish="Hyderabadi Chicken Biryani" ask="Chicken biryani under ₹250" tone="tomato">
              <LoginPage />
            </PlateLayout>
          </Guard>
        }
      />
      <Route
        path="/signup"
        element={
          <Guard area="public">
            <PlateLayout dish="Mysore Masala Dosa" ask="Spicy veg dosa under ₹300" tone="gold">
              <SignupPage />
            </PlateLayout>
          </Guard>
        }
      />
      <Route
        path="/onboarding"
        element={
          <Guard area="onboarding">
            <BareLayout>
              <OnboardingPage />
            </BareLayout>
          </Guard>
        }
      />
      <Route
        path="/authorize"
        element={
          <Guard area="consent">
            <BareLayout>
              <AuthorizePage />
            </BareLayout>
          </Guard>
        }
      />
      <Route
        path="/approve/:id"
        element={
          <Guard area="consent">
            <BareLayout>
              <ApprovePage />
            </BareLayout>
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
        <Route path="/chat/:chatId?" element={<ChatPage />} />
        <Route path="/restaurants" element={<RestaurantsPage />} />
        <Route path="/restaurants/:id" element={<RestaurantPage />} />
        <Route path="/orders" element={<OrdersPage />} />
        <Route path="/orders/:id" element={<OrderPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/connect" element={<ConnectPage />} />
        <Route path="/safety" element={<SafetyPage />} />
      </Route>
      {/* A group order's guests have no Twiggy account: no Guard, signed in or not. */}
      <Route
        path="/g/:code"
        element={
          <BareLayout>
            <GuestGroupPage />
          </BareLayout>
        }
      />
      <Route
        path="/photos"
        element={
          <BareLayout>
            <PhotosPage />
          </BareLayout>
        }
      />
      <Route
        path="*"
        element={
          <BareLayout>
            <NotFoundPage />
          </BareLayout>
        }
      />
    </Routes>
  );
}
