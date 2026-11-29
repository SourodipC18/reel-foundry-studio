import "./studio.css";
export const metadata = {
  title: "Reel Foundry · Clipping studio",
  description:
    "A private workspace for turning approved creator footage into vertical video.",
};
export default function Layout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
