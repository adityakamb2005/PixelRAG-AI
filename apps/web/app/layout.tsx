import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = {
  title: "PixelRAG — Your documents, in focus",
  description: "Ask questions of your PDFs and follow the visual evidence.",
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
