import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "MindWeave AI Studio",
  description: "Local-first AI Studio for RAG apps, agents, SQL analytics, and workflows",
};

const THEME_INIT = `try{var t=localStorage.getItem('mindweave_theme');if(t==='dark'||(!t&&window.matchMedia('(prefers-color-scheme: dark)').matches)){document.documentElement.dataset.theme='dark';}}catch(e){}`;

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT }} />
      </head>
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
