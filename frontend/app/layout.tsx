import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Voice Canvas",
  description: "Realtime OpenAI voice agent with generative UI",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
