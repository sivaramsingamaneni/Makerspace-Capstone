import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Makerspace Studio",
  description:
    "Integrated Resource Planning and Operations Management System for Makerspaces.",
  icons: {
    icon: "/icon.svg",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-canvas text-foreground antialiased">
        {children}
      </body>
    </html>
  );
}
