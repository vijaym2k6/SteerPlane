import type { Metadata } from 'next';

export const metadata: Metadata = {
  title: 'Runs Dashboard',
  description:
    'Watch every AI agent run step by step: actions, tokens, cost, latency and status, with spend per model, so you can see what an agent did and why a limit stopped it.',
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
