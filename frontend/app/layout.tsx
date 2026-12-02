import type { Metadata } from "next";
import Nav from "@/components/Nav";
import "./globals.css";

export const metadata: Metadata = {
  title: "DocIntel — Document Intelligence",
  description: "AI-powered invoice extraction, validation and search",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <div className="shell">
          <aside className="sidebar">
            <div className="brand">
              <div className="brand-mark">DI</div>
              DocIntel
            </div>
            <Nav />
            <div className="sidebar-foot">OCR · LLM extraction · validation · search</div>
          </aside>
          <main className="main">{children}</main>
        </div>
      </body>
    </html>
  );
}
