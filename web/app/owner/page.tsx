import Studio from "../studio";
export const dynamic = "force-dynamic";
export const metadata = {
  title: "Owner workspace · Reel Foundry",
  robots: { index: false, follow: false },
};

export default function OwnerPage() {
  const origin =
    process.env.SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key =
    process.env.SUPABASE_PUBLISHABLE_KEY ||
    process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ||
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY ||
    process.env.SUPABASE_ANON_KEY;
  return <Studio origin={origin || ""} publicKey={key || ""} managedEnabled={Boolean(process.env.VIZARD_API_KEY && Number(process.env.VIZARD_DAILY_MINUTES) > 0)} />;
}
