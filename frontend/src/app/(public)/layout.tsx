import { PublicFooter, PublicHeader } from "@/components/site/public-chrome";

/** Landing and sign-in: no workspace navigation, just the logo, the theme and one action. */
export default function PublicLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      <PublicHeader />
      <main id="main" className="flex flex-1 flex-col">
        {children}
      </main>
      <PublicFooter />
    </>
  );
}
