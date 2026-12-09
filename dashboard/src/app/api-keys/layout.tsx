import type { Metadata } from 'next';

export const metadata: Metadata = {
  title: 'API Keys',
  description:
    'Create, rename, pause and revoke the API keys your AI agents use, and set spend limits, allowed models and rate limits for each key from one place in the SteerPlane console.',
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
