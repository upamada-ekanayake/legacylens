import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "LegacyLens · Codebase archaeology & blast radius",
  description:
    "Analyze a repository, map module dependencies, trace the blast radius of a change, and ask grounded questions by chat or voice.",
};

export const viewport: Viewport = {
  themeColor: "#0284c7",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="h-full">{children}</body>
    </html>
  );
}
