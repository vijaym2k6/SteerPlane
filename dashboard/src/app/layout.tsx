import type { Metadata } from 'next';
import { Wix_Madefor_Display, Wix_Madefor_Text } from 'next/font/google';
import './globals.css';
import './dusk.css';
import Navbar from '@/components/Navbar';
import DemoBanner from '@/components/DemoBanner';
import DemoNotice from '@/components/DemoNotice';
import SmoothScroll from '@/components/SmoothScroll';

// Same type as steerplane.com. next/font serves the files from this app, so visitor IPs never reach Google.
const display = Wix_Madefor_Display({ subsets: ['latin'], weight: ['500', '600'], variable: '--dk-font-display' });
const text = Wix_Madefor_Text({ subsets: ['latin'], weight: ['400', '500', '600'], variable: '--dk-font-body' });

export const metadata: Metadata = {
  title: 'SteerPlane: The Safety Layer for the AGI Era',
  description:
    'SteerPlane is runtime guardrails for live AI agents. Run an agent against spend, step and tool-call limits, stop loops, and see every step of every run in one console.',
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={`${display.variable} ${text.variable}`}>
        <SmoothScroll />
        {/* Same background clip as steerplane.com: 720p for phones and tablets, 1080p for larger screens. */}
        <div className="bg-video-container">
          <video autoPlay loop muted playsInline preload="auto" poster="/bg-poster.jpg" className="bg-video">
            <source src="/bg-720.mp4" type="video/mp4" media="(max-width: 1024px)" />
            <source src="/bg-1080.mp4" type="video/mp4" />
          </video>
          <div className="bg-video-overlay" />
        </div>

        <div className="bg-orb-1" />
        <div className="bg-orb-2" />
        <div className="bg-orb-3" />

        <div className="app-container">
          <DemoBanner />
          <Navbar />

          <main className="main-content">
            <DemoNotice />
            {children}
          </main>
        </div>
      </body>
    </html>
  );
}
