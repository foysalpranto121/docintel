"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { apiGet } from "@/lib/api";
import Icon from "@/components/Icon";
import { useInterval } from "@/components/ui";

interface ShellStats {
  config?: { extractor: string; llm_model: string | null; embedding_model: string };
  documents: { by_status: Record<string, number> };
}

const NAV = [
  { href: "/", label: "Overview", icon: "overview" },
  { href: "/documents", label: "Documents", icon: "documents" },
  { href: "/documents?status=needs_review", label: "Review queue", icon: "review", badge: true },
  { href: "/upload", label: "Upload", icon: "upload" },
  { href: "/search", label: "Search", icon: "search" },
  { href: "/reconcile", label: "Cross-verify", icon: "verify" },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const [stats, setStats] = useState<ShellStats | null>(null);
  const [online, setOnline] = useState<boolean | null>(null);
  const [query, setQuery] = useState("");

  const load = useCallback(async () => {
    try {
      setStats(await apiGet<ShellStats>("/stats"));
      setOnline(true);
    } catch {
      setOnline(false);
    }
  }, []);
  useEffect(() => void load(), [load]);
  useInterval(load, 15000);
  const reviewCount = stats?.documents.by_status.needs_review ?? 0;

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">DI</div>
          <div>
            <div className="brand-name">DocIntel</div>
            <div className="brand-sub">Accounts payable</div>
          </div>
        </div>
        <Suspense fallback={null}>
          <NavLinks path={path} reviewCount={reviewCount} />
        </Suspense>
        <div className="sys" aria-live="polite">
          <b style={{ color: "var(--ink)" }}>System</b>
          <span className="row" style={{ gap: 8 }}>
            <span className="dot" style={{ background: online === false ? "var(--err-solid)" : online ? "var(--ok-solid)" : "#98a2b3" }} />
            {online === false ? "API unreachable" : online ? "API and database connected" : "Connecting"}
          </span>
          {stats?.config && (
            <span className="muted">Extraction: {stats.config.extractor}{stats.config.llm_model ? ` (${stats.config.llm_model})` : ""}</span>
          )}
        </div>
      </aside>
      <div className="content">
        <header className="topbar">
          <form role="search" onSubmit={(e) => { e.preventDefault(); if (query.trim()) router.push(`/search?q=${encodeURIComponent(query.trim())}`); }}>
            <label className="search-box">
              <Icon name="search" size={16} />
              <span className="sr-only">Search documents</span>
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search invoices, suppliers or invoice numbers" />
              <span className="kbd" aria-hidden="true">Enter</span>
            </label>
          </form>
          <span className="spacer" />
          <Link href="/upload" className="btn btn-primary"><Icon name="upload" size={16} />Upload documents</Link>
        </header>
        <main id="main">{children}</main>
      </div>
    </div>
  );
}

function NavLinks({ path, reviewCount }: { path: string; reviewCount: number }) {
  const params = useSearchParams();
  const reviewView = path === "/documents" && params.get("status") === "needs_review";
  const isActive = (href: string) => {
    if (href === "/") return path === "/";
    if (href.startsWith("/documents?")) return reviewView;
    if (href === "/documents") return path.startsWith("/documents") && !reviewView;
    return path.startsWith(href);
  };
  return (
    <nav aria-label="Main" className="stack" style={{ gap: 2 }}>
      {NAV.map((n) => (
        <Link key={n.label} href={n.href} className={`nav-link${isActive(n.href) ? " active" : ""}`}
          aria-current={isActive(n.href) ? "page" : undefined}>
          <Icon name={n.icon} />
          {n.label}
          {n.badge && reviewCount > 0 && <span className="count" aria-label={`${reviewCount} documents`}>{reviewCount}</span>}
        </Link>
      ))}
    </nav>
  );
}
