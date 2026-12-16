import "@fontsource/bricolage-grotesque/600";
import "@fontsource/bricolage-grotesque/700";
import "@fontsource/bricolage-grotesque/800";
import "@fontsource/instrument-sans/400";
import "@fontsource/instrument-sans/500";
import "@fontsource/instrument-sans/600";
import "@fontsource/instrument-sans/700";
import "./styles.css";
import "./admin/admin.css";
import "./stockist/stockist.css";
import "./buyer/buyer.css";

import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { AuthProvider, useAuth } from "./lib/auth";
import CompanyLogin from "./pages/CompanyLogin";
import Home from "./pages/Home";
import Signup from "./pages/Signup";
import Invite from "./pages/Invite";
import { ForgotPassword, ResetPassword } from "./pages/Password";
import StaffLogin from "./pages/StaffLogin";
import AdminShell from "./admin/AdminShell";
import Dashboard from "./admin/pages/Dashboard";
import { Signups, Documents } from "./admin/pages/Onboarding";
import { Companies, CompanyPage } from "./admin/pages/Companies";
import { Users, UserPage, TeamPage } from "./admin/pages/People";
import Access from "./admin/pages/Access";
import { Settings, Masters } from "./admin/pages/Config";
import { Stock, Products, Requirements } from "./admin/pages/Market";
import { Deals, Orders, Disputes, Commission } from "./admin/pages/Trade";
import { Reports, Audit } from "./admin/pages/Insight";
import { Notifications, ViewAs, Privacy, Health } from "./admin/pages/Support";
import CompanyTeam from "./pages/CompanyTeam";
import CompanySettings from "./pages/CompanySettings";
import { SupportViewStart } from "./pages/SupportView";
import StockistShell from "./stockist/StockistShell";
import StockistHome from "./stockist/pages/Home";
import StockToday from "./stockist/pages/Stock";
import Rates from "./stockist/pages/Rates";
import Approvals from "./stockist/pages/Approvals";
import Warehouses from "./stockist/pages/Warehouses";
import Enquiries, { EnquiryPage } from "./stockist/pages/Enquiries";
import { Deals as SDeals, Orders as SOrders, Disputes as SDisputes } from "./stockist/pages/Trade";
import { Reports as SReports, Team as STeam } from "./stockist/pages/Company";
import BuyerShell from "./buyer/BuyerShell";
import BuyerHome from "./buyer/pages/Home";
import Find from "./buyer/pages/Find";
import BEnquiries, { EnquiryPage as BEnquiryPage, ItemPage } from "./buyer/pages/Enquiries";
import { Deals as BDeals, Orders as BOrders, Disputes as BDisputes } from "./buyer/pages/Trade";
import { Credit, Team as BTeam } from "./buyer/pages/Company";
import Addresses from "./buyer/pages/Addresses";
import { Activity, Profile, Support as CompanySupport } from "./pages/company/CompanyPages";
import SupportTickets from "./admin/pages/SupportTickets";

function Private({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="center">Loading…</div>;
  return user ? <>{children}</> : <Navigate to="/login" replace />;
}

function AdminOnly({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="center">Loading…</div>;
  if (!user) return <Navigate to="/admin/login" replace />;
  if (user.org.type !== "platform") return <Navigate to="/home" replace />;
  return <AdminShell>{children}</AdminShell>;
}

const ADMIN_ROUTES: [string, ReactNode][] = [
  ["", <Dashboard />], ["signups", <Signups />], ["documents", <Documents />], ["orgs", <Companies />], ["orgs/:id", <CompanyPage />],
  ["users", <Users />], ["users/:id", <UserPage />], ["team", <TeamPage />], ["access", <Access />], ["settings", <Settings />],
  ["masters", <Masters />], ["stock", <Stock />], ["products", <Products />], ["requirements", <Requirements />], ["deals", <Deals />],
  ["orders", <Orders />], ["disputes", <Disputes />], ["commission", <Commission />], ["reports", <Reports />], ["audit", <Audit />],
  ["support", <SupportTickets />], ["notifications", <Notifications />], ["view-as", <ViewAs />], ["privacy", <Privacy />], ["health", <Health />],
];

function StockistOnly({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="center">Loading…</div>;
  if (!user) return <Navigate to="/login" replace />;
  if (user.org.type !== "stockist" || user.org.status !== "active") return <Navigate to="/home" replace />;
  return <StockistShell>{children}</StockistShell>;
}

const STOCKIST_ROUTES: [string, ReactNode][] = [
  ["", <StockistHome />], ["stock", <StockToday />], ["rates", <Rates />], ["approvals", <Approvals />], ["warehouses", <Warehouses />],
  ["enquiries", <Enquiries />], ["enquiries/:id", <EnquiryPage />], ["deals", <SDeals />], ["orders", <SOrders />], ["disputes", <SDisputes />],
  ["reports", <SReports />], ["team", <STeam />], ["profile", <Profile base="/stockist" />], ["activity", <Activity />],
  ["support", <CompanySupport base="/stockist" />],
];

// Unverified buyers get the shell too (with a notice): they can look around; the API refuses trading.
function BuyerOnly({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="center">Loading…</div>;
  if (!user) return <Navigate to="/login" replace />;
  if (user.org.type !== "buyer" || !["active", "pending_verification"].includes(user.org.status)) return <Navigate to="/home" replace />;
  return <BuyerShell>{children}</BuyerShell>;
}

const BUYER_ROUTES: [string, ReactNode][] = [
  ["", <BuyerHome />], ["find", <Find />], ["enquiries", <BEnquiries />], ["enquiries/:id", <BEnquiryPage />], ["items/:rid", <ItemPage />],
  ["deals", <BDeals />], ["orders", <BOrders />], ["disputes", <BDisputes />], ["credit", <Credit />], ["team", <BTeam />],
  ["addresses", <Addresses />], ["profile", <Profile base="/buyer" />], ["activity", <Activity />], ["support", <CompanySupport base="/buyer" />],
];

function GuestOnly({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="center">Loading…</div>;
  return user ? <Navigate to="/home" replace /> : <>{children}</>;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <div className="fx-bg" aria-hidden="true"><i /><b /></div>
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/" element={<Navigate to="/home" replace />} />
          <Route path="/login" element={<GuestOnly><CompanyLogin /></GuestOnly>} />
          <Route path="/admin/login" element={<GuestOnly><StaffLogin kind="admin" /></GuestOnly>} />
          <Route path="/nbfc/login" element={<GuestOnly><StaffLogin kind="nbfc" /></GuestOnly>} />
          <Route path="/invite/:token" element={<Invite />} />
          <Route path="/forgot-password" element={<GuestOnly><ForgotPassword /></GuestOnly>} />
          <Route path="/reset-password/:token" element={<ResetPassword />} />
          <Route path="/signup" element={<GuestOnly><Signup /></GuestOnly>} />
          <Route path="/home" element={<Private><Home /></Private>} />
          <Route path="/team" element={<Private><CompanyTeam /></Private>} />
          <Route path="/settings" element={<Private><CompanySettings /></Private>} />
          <Route path="/support-view" element={<SupportViewStart />} />
          {STOCKIST_ROUTES.map(([path, el]) => <Route key={"s" + path} path={`/stockist${path ? "/" + path : ""}`} element={<StockistOnly>{el}</StockistOnly>} />)}
          {BUYER_ROUTES.map(([path, el]) => <Route key={"b" + path} path={`/buyer${path ? "/" + path : ""}`} element={<BuyerOnly>{el}</BuyerOnly>} />)}
          {ADMIN_ROUTES.map(([path, el]) => <Route key={path} path={`/admin${path ? "/" + path : ""}`} element={<AdminOnly>{el}</AdminOnly>} />)}
          <Route path="*" element={<Navigate to="/home" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);
